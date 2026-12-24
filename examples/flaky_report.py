# Example: a job that fails twice and then works, so the logs show the retries and the trace.
# Run it with: uv run python examples/flaky_report.py --once

import itertools

from platform_kit import Service, ServiceSettings, get_logger

service = Service(
    ServiceSettings(env="dev", name="flaky-report", log_format="text", trace_exporter="console")
)
log = get_logger("report")
calls = itertools.count(1)


@service.job(cron="0 6 * * 1-5", base=0.1)
def daily_report():
    if next(calls) < 3:
        raise ConnectionError("database not ready")
    log.info("Report written", extra={"rows": 42, "api_key": "shown as ***"})


if __name__ == "__main__":
    raise SystemExit(service.main())
