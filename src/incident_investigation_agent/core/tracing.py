"""Spans for one investigation.

The span names the run, the tool, and the model turn. It does not carry the
query, the note, or a secret. An empty OTEL_EXPORTER_OTLP_ENDPOINT keeps the
spans in this process. An http URL exports them.
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterator
from contextlib import contextmanager

from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import Status, StatusCode

_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,80}$")
_SERVICE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,118}$")
_TOOL = re.compile(r"^[a-z][a-z0-9_]{0,40}$")
_PROVIDER = frozenset({"bedrock", "ollama", "openrouter", "openai"})
_TOOL_STATUS = frozenset({"completed", "failed", "replayed", "limited", "refused"})

_provider: TracerProvider | None = None
_mode = "off"
_memory: InMemorySpanExporter | None = None


def endpoint_from_env() -> str:
    return os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT", "").strip()


def configure_tracing(endpoint: str = "") -> str:
    """Install the tracer once. Return ``otlp`` when spans are exported, else ``off``.

    A URL that is not http or https is refused, including on a later call.
    """
    global _provider, _mode
    endpoint = endpoint.strip()
    if endpoint and not endpoint.startswith(("http://", "https://")):
        raise ValueError("OTEL_EXPORTER_OTLP_ENDPOINT must start with http:// or https://.")
    if _provider is not None:
        return _mode
    service = os.environ.get("OTEL_SERVICE_NAME", "").strip() or "case-file"
    if not _SERVICE.fullmatch(service):
        service = "case-file"
    _provider = TracerProvider(resource=Resource.create({"service.name": service}))
    if endpoint:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

        _provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint)))
        _mode = "otlp"
    else:
        _mode = "off"
    trace.set_tracer_provider(_provider)
    return _mode


def flush_tracing() -> None:
    """Send spans that are still buffered. A worker with no exporter returns immediately."""
    if _provider is not None:
        _provider.force_flush()


def memory_spans() -> InMemorySpanExporter:
    """Tests read finished spans from here. No collector is contacted."""
    global _memory
    configure_tracing("")
    if _memory is None:
        _memory = InMemorySpanExporter()
        assert _provider is not None
        _provider.add_span_processor(SimpleSpanProcessor(_memory))
    _memory.clear()
    return _memory


def _tracer():
    return trace.get_tracer("incident_investigation_agent")


def _put(span, key: str, value: object, pattern: re.Pattern[str]) -> None:
    if value is None:
        return
    text = str(value).strip()
    if text and pattern.fullmatch(text):
        span.set_attribute(key, text)


@contextmanager
def investigation_span(
    case_id: object | None,
    run_id: object | None,
    service: str = "",
) -> Iterator[object]:
    """One span named ``investigation``. Attributes are the ids and the owning service."""
    with _tracer().start_as_current_span("investigation") as span:
        _put(span, "case.id", case_id, _ID)
        _put(span, "run.id", run_id, _ID)
        _put(span, "incident.service", service, _SERVICE)
        yield span


def fail_span(span) -> None:
    """Mark the span failed. The error text stays off the span."""
    span.set_status(Status(StatusCode.ERROR))


def inside_span() -> bool:
    return trace.get_current_span().get_span_context().is_valid


@contextmanager
def tool_span(name: str) -> Iterator[object]:
    """One child span named ``tool``. The attribute is the tool name."""
    with _tracer().start_as_current_span("tool") as span:
        _put(span, "tool.name", name, _TOOL)
        yield span


def set_tool_status(span, status: str) -> None:
    """Record completed, failed, replayed, limited, or refused. Anything else is failed."""
    if status not in _TOOL_STATUS:
        status = "failed"
    span.set_attribute("tool.status", status)
    if status == "failed":
        fail_span(span)


@contextmanager
def model_span(provider: str) -> Iterator[None]:
    """One child span named ``model``. The attribute is the provider name."""
    with _tracer().start_as_current_span("model") as span:
        if provider in _PROVIDER:
            span.set_attribute("model.provider", provider)
        yield
