# Scheduled jobs: run on an interval or a cron schedule (UTC), each in its own thread.
# A job never overlaps itself, is retried when it fails, and alerts once on failure and once on recovery.

import threading
from datetime import UTC, datetime, timedelta

from opentelemetry.trace import Status, StatusCode

from .logs import get_logger
from .retry import retry

log = get_logger(__name__)


class Stopping(BaseException):
    """Raised inside a waiting retry when the service stops."""


# Five-field cron schedule. next() gives the first matching minute after a moment.
class Cron:
    RANGES = ((0, 59), (0, 23), (1, 31), (1, 12), (0, 7))

    def __init__(self, text):
        fields = text.split()
        if len(fields) != 5:
            raise ValueError(f"Cron schedule needs 5 fields: {text!r}")
        try:
            parsed = [self._field(field, *limits) for field, limits in zip(fields, self.RANGES, strict=True)]
        except ValueError:
            raise ValueError(f"Cron schedule not understood: {text!r}") from None
        self.minutes, self.hours, self.days, self.months, weekdays = parsed
        self.weekdays = {day % 7 for day in weekdays}
        self.any_day, self.any_weekday = fields[2].startswith("*"), fields[4].startswith("*")

    @staticmethod
    def _field(text, low, high):
        values = set()
        for part in text.split(","):
            span, _, step = part.partition("/")
            first, _, last = span.partition("-")
            start, end = (low, high) if span == "*" else (int(first), int(last or (high if step else first)))
            if not low <= start <= end <= high or int(step or 1) < 1:
                raise ValueError(text)
            values.update(range(start, end + 1, int(step or 1)))
        return values

    def _runs_on(self, day):
        in_month, in_week = day.day in self.days, day.isoweekday() % 7 in self.weekdays
        # Standard cron: when both day fields are set, either one is enough.
        both = in_month and in_week if self.any_day or self.any_weekday else in_month or in_week
        return day.month in self.months and both

    def next(self, after):
        midnight = after.replace(hour=0, minute=0, second=0, microsecond=0)
        for offset in range(366 * 8):
            day = midnight + timedelta(days=offset)
            if not self._runs_on(day):
                continue
            for hour in sorted(self.hours):
                for minute in sorted(self.minutes):
                    moment = day.replace(hour=hour, minute=minute)
                    if moment > after:
                        return moment
        raise ValueError("Cron schedule never runs")


# One function with its schedule, retry rules and the result of its last run.
class Job:
    def __init__(self, function, every=None, cron=None, attempts=3, base=1.0, timeout=None):
        if (every is None) == (cron is None):
            raise ValueError("Give a job either every= or cron=")
        if every is not None and every <= 0:
            raise ValueError("every must be more than 0 seconds")
        self.function, self.name = function, function.__name__
        self.every, self.cron = every, Cron(cron) if cron else None
        if self.cron:
            self.cron.next(datetime.now(UTC))  # fails now if the schedule never runs
        self.attempts, self.base, self.timeout = attempts, base, timeout
        self.state = {"runs": 0, "ok": None, "last_run": None, "last_error": None}

    def seconds_until_next(self, now):
        # A slow run skips the times it missed instead of running them all at once.
        if self.cron:
            return (self.cron.next(now) - now).total_seconds()
        return self.every


# Runs the jobs. Each run is one trace, holding every retry.
class Scheduler:
    def __init__(self, tracer, alerter):
        self.tracer, self.alerter = tracer, alerter
        self.jobs, self.threads = {}, []
        self.stopping = threading.Event()

    def add(self, job):
        if job.name in self.jobs:
            raise ValueError(f"There is already a job named {job.name}")
        self.jobs[job.name] = job

    # The heart of a run: trace it, retry it, record the result, and alert only when the result changes.
    def run_once(self, job):
        tries = 0

        def attempt():
            nonlocal tries
            tries += 1
            return job.function()

        attempt.__name__ = job.name
        guarded = retry(attempts=job.attempts, base=job.base, timeout=job.timeout, sleep=self._pause)(attempt)
        was_ok = job.state["ok"]
        with self.tracer.start_as_current_span(f"job {job.name}", record_exception=False) as span:
            span.set_attribute("job.name", job.name)
            job.state["last_run"] = datetime.now(UTC).isoformat(timespec="seconds")
            try:
                guarded()
                error = None
            except Exception as caught:
                error = caught
                span.record_exception(caught)
                span.set_status(Status(StatusCode.ERROR, type(caught).__name__))
            span.set_attribute("job.attempts", tries)
            job.state.update(
                runs=job.state["runs"] + 1, ok=error is None, last_error=repr(error) if error else None
            )
            trace_id = f"{span.get_span_context().trace_id:032x}"
            if error:
                log.error("Job failed", extra={"job": job.name, "attempts": tries}, exc_info=error)
                if was_ok is not False:
                    self.alerter.send(
                        f"job {job.name} failed after {tries} attempts: {type(error).__name__}",
                        job=job.name,
                        status="failed",
                        trace_id=trace_id,
                    )
            else:
                log.info("Job finished", extra={"job": job.name, "attempts": tries})
                if was_ok is False:
                    self.alerter.send(
                        f"job {job.name} recovered", job=job.name, status="recovered", trace_id=trace_id
                    )
        return error is None

    def start(self):
        for job in self.jobs.values():
            thread = threading.Thread(target=self._loop, args=(job,), name=job.name, daemon=True)
            thread.start()
            self.threads.append(thread)

    def stop(self, grace=10.0):
        self.stopping.set()
        for thread in self.threads:
            thread.join(grace)
            if thread.is_alive():
                log.warning("Job still running at shutdown", extra={"job": thread.name})

    def _pause(self, seconds):
        if self.stopping.wait(seconds):
            raise Stopping

    def _loop(self, job):
        try:
            if job.every:
                self.run_once(job)
            while not self.stopping.wait(job.seconds_until_next(datetime.now(UTC))):
                self.run_once(job)
        except Stopping:
            log.info("Job stopped before its next retry", extra={"job": job.name})
