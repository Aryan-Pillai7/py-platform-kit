# Logs: one JSON object or one text line per record, with the current trace ID.
# Extra fields whose names look like secrets are masked.

import json
import logging
import re
import sys
from datetime import UTC, datetime

from opentelemetry import trace

SECRET = re.compile(r"password|passwd|secret|token|api_?key|authorization|cookie", re.IGNORECASE)
STANDARD = set(vars(logging.makeLogRecord({}))) | {"message", "asctime", "taskName"}


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)


# Called once by Service: sends all logs, including those of other libraries, through one format.
def configure(service: str, env: str, level: str = "INFO", style: str = "json") -> None:
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(Formatter(service, env, style))
    logging.basicConfig(level=level, handlers=[handler], force=True)


class Formatter(logging.Formatter):
    def __init__(self, service, env, style):
        super().__init__()
        self.service, self.env, self.style = service, env, style

    def format(self, record):
        entry = {
            "time": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "message": record.getMessage(),
            "logger": record.name,
            "service": self.service,
            "env": self.env,
        }
        context = trace.get_current_span().get_span_context()
        if context.is_valid:
            entry["trace_id"] = f"{context.trace_id:032x}"
            entry["span_id"] = f"{context.span_id:016x}"
        extra = {k: mask(k, v) for k, v in vars(record).items() if k not in STANDARD}
        if record.exc_info:
            extra["exception"] = self.formatException(record.exc_info)
        if self.style == "json":
            # The kit's own fields win, so an extra field cannot fake them.
            return json.dumps(extra | entry, default=str, ensure_ascii=False)
        error = extra.pop("exception", None)
        fields = "".join(f" {k}={v}" for k, v in extra.items())
        trace_id = f" trace={entry['trace_id'][:8]}" if context.is_valid else ""
        line = f"{entry['time'][11:23]} {record.levelname:<7} {entry['message']}{fields}{trace_id}"
        return f"{line}\n{error}" if error else line


# Replaces values whose names look like secrets, also inside nested data.
def mask(key, value):
    if SECRET.search(str(key)):
        return "***"
    if isinstance(value, dict):
        return {k: mask(k, v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [mask("", item) for item in value]
    return value
