"""Traces (architecture section 24), with OpenTelemetry.

Every step of every request is a span carrying the request's tracking number
(job_id). On the PC the spans go to Aspire Dashboard; at work to Application
Insights. Only the OTLP endpoint setting changes.

Rule: no span attribute ever holds real result rows, private values or a secret.
Callers pass queries only after redact_sql() has hidden their literal values.
"""
from __future__ import annotations

import contextlib
import os

from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

_configured = False


def setup(service_name: str = "safe-query") -> None:
    global _configured
    if _configured:
        return
    provider = TracerProvider(resource=Resource.create({"service.name": service_name}))
    endpoint = os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT")
    if endpoint:
        from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter

        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint, insecure=True)))
    trace.set_tracer_provider(provider)
    _configured = True


def tracer():
    setup()
    return trace.get_tracer("safe_query")


@contextlib.contextmanager
def step_span(name: str, job_id: str | None = None, **attributes):
    with tracer().start_as_current_span(name) as span:
        if job_id:
            span.set_attribute("safe_query.job_id", job_id)
        for key, value in attributes.items():
            if value is not None:
                span.set_attribute(f"safe_query.{key}", value if isinstance(value, (str, int, float, bool)) else str(value))
        yield span


def flush() -> None:
    provider = trace.get_tracer_provider()
    if hasattr(provider, "force_flush"):
        provider.force_flush()
