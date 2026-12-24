# Service: sets up logs, tracing, alerts and jobs from the settings, and serves GET /healthz.
# Run with --once to run every job one time, for example from an outside scheduler.

import argparse
import json
import signal
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import logs, telemetry
from .alerts import Alerter
from .config import ServiceSettings
from .jobs import Job, Scheduler

log = logs.get_logger(__name__)


# What a service creates: give it settings, register jobs with @service.job, then call main().
class Service:
    def __init__(self, settings: ServiceSettings):
        self.settings = settings
        logs.configure(settings.name, settings.env, settings.log_level, settings.log_format)
        self.tracing = telemetry.configure(
            settings.name, settings.env, settings.trace_exporter, settings.otlp_endpoint
        )
        self.tracer = self.tracing.get_tracer(settings.name)
        webhook = settings.alert_webhook.get_secret_value() if settings.alert_webhook else None
        self.scheduler = Scheduler(self.tracer, Alerter(settings.name, settings.env, webhook))

    def job(self, every=None, cron=None, attempts=3, base=1.0, timeout=None):
        """Register a function to run every N seconds, or on a cron schedule in UTC."""

        def register(function):
            self.scheduler.add(Job(function, every, cron, attempts, base, timeout))
            return function

        return register

    def health(self):
        jobs = {name: dict(job.state) for name, job in self.scheduler.jobs.items()}
        failing = any(state["ok"] is False for state in jobs.values())
        # Error text stays in the logs, because this page needs no sign-in.
        for state in jobs.values():
            state.pop("last_error")
        return {"service": self.settings.name, "status": "degraded" if failing else "ok", "jobs": jobs}

    def run_once(self):
        results = [self.scheduler.run_once(job) for job in self.scheduler.jobs.values()]
        self.tracing.shutdown()
        return all(results)

    # Runs until stopped by Ctrl+C or SIGTERM, then lets running jobs finish and sends the last traces.
    def run(self, stop: threading.Event | None = None):
        stop = stop or threading.Event()
        if threading.current_thread() is threading.main_thread():
            for name in (signal.SIGINT, signal.SIGTERM):
                signal.signal(name, lambda *_: stop.set())
        server = ThreadingHTTPServer((self.settings.host, self.settings.port), self._handler())
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.scheduler.start()
        log.info("Service started", extra={"port": server.server_port, "jobs": list(self.scheduler.jobs)})
        while not stop.wait(0.5):  # short waits keep Ctrl+C working on Windows
            pass
        self.scheduler.stop()
        server.shutdown()
        server.server_close()
        log.info("Service stopped")
        self.tracing.shutdown()

    def main(self, argv=None):
        parser = argparse.ArgumentParser(prog=self.settings.name)
        parser.add_argument("--once", action="store_true", help="run every job once, then exit")
        if parser.parse_args(argv).once:
            return 0 if self.run_once() else 1
        self.run()
        return 0

    def _handler(self):
        service = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                found = self.path == "/healthz"
                body = json.dumps(service.health() if found else {"error": "not found"}).encode()
                self.send_response(200 if found else 404)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_):
                pass

        return Handler
