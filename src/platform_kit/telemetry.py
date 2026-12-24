# Tracing: sends OpenTelemetry spans to an OTLP collector, or prints them for local work.

import sys

from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, ConsoleSpanExporter, SimpleSpanProcessor


# Called once by Service: chooses where traces go.
def configure(service: str, env: str, exporter: str, endpoint: str | None = None) -> TracerProvider:
    provider = TracerProvider(
        resource=Resource.create({"service.name": service, "deployment.environment.name": env})
    )
    if exporter == "console":
        console = ConsoleSpanExporter(out=sys.stderr, formatter=one_line)
        provider.add_span_processor(SimpleSpanProcessor(console))
    elif exporter == "otlp":
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

        url = endpoint.rstrip("/") + "/v1/traces"
        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=url, timeout=5)))
    return provider


def one_line(span):
    milliseconds = (span.end_time - span.start_time) / 1e6
    return (
        f"span {span.name} {span.status.status_code.name} {milliseconds:.1f}ms "
        f"trace={span.context.trace_id:032x}\n"
    )
