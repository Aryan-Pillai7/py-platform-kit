# Retries: exponential backoff with random jitter and an optional time limit.
# Works as a decorator on normal and async functions.

import asyncio
import functools
import inspect
import random
import time

from .logs import get_logger

log = get_logger(__name__)


# Used by jobs and alerts, and directly by services for calls that can fail for a moment.
def retry(attempts=3, base=0.5, max_delay=30.0, on=(Exception,), timeout=None, sleep=time.sleep):
    """Retry on the given errors. `timeout` limits the total time in seconds, counting the waits."""
    if attempts < 1:
        raise ValueError("attempts must be at least 1")

    def decorate(function):
        name = getattr(function, "__name__", "call")

        def wait_after(error, attempt, started):
            delay = random.uniform(0, min(max_delay, base * 2 ** (attempt - 1)))  # noqa: S311
            too_late = timeout is not None and time.monotonic() - started + delay > timeout
            if attempt >= attempts or too_late:
                raise error
            log.warning(
                "%s failed, retrying",
                name,
                extra={"attempt": attempt, "wait": round(delay, 2), "error": repr(error)},
            )
            return delay

        if inspect.iscoroutinefunction(function):

            @functools.wraps(function)
            async def run_async(*args, **kwargs):
                started, attempt = time.monotonic(), 1
                while True:
                    try:
                        return await function(*args, **kwargs)
                    except on as error:
                        delay = wait_after(error, attempt, started)
                    await asyncio.sleep(delay)
                    attempt += 1

            return run_async

        @functools.wraps(function)
        def run(*args, **kwargs):
            started, attempt = time.monotonic(), 1
            while True:
                try:
                    return function(*args, **kwargs)
                except on as error:
                    delay = wait_after(error, attempt, started)
                sleep(delay)
                attempt += 1

        return run

    return decorate
