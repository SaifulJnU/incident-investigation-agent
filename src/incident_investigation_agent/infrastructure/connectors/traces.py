"""Read one trace and join a log line to a span. Does not write to the tracing system."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path

from strands import tool

from incident_investigation_agent.core.config import Settings
from incident_investigation_agent.infrastructure.connectors.http import ConnectorError, request_json_once
from incident_investigation_agent.infrastructure.connectors.mapping import require_service
from incident_investigation_agent.infrastructure.redact import configured_secrets, redact

_MARK = re.compile(r"(?i)\b(?:trace(?:_id)?|traceId)[=:]([0-9a-fA-F]{8,32})\b")
_BARE = re.compile(r"^[0-9a-fA-F]{8,32}$")
_TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9.=_-]{2,}")
_HTTPS = re.compile(
    r"^https://[A-Za-z0-9.-]+(?::[0-9]+)?(?:/[A-Za-z0-9._~:/?#\[\]@!$&'()*+,;=%-]*)?$"
)
_LOCAL = re.compile(r"^http://(?:127\.0\.0\.1|localhost)(?::[0-9]+)?(?:/.*)?$")
_SPAN_CAP = 8
_LINE_CAP = 500


def tools_for(settings: Settings, service: str | None):
    def run(query: str) -> str:
        """Read one trace for this case and join a log line to its span. Read-only.

        Args:
            query: A trace id, or a log line that contains trace=<id>
        """
        return read_trace(settings, service, query, 20)

    run.__name__ = "read_trace"
    return [tool(run)]


def read_trace(
    settings: Settings,
    service: str | None,
    query: str,
    limit: int = 20,
    started_at: datetime | None = None,
) -> str:
    """The spans for one trace. A log line is returned joined to the span it belongs to."""
    del limit, started_at
    scoped = require_service(service)
    if scoped is None:
        return "No service is set on this case, so traces were not read."
    trace_id = _trace_id(query)
    if trace_id is None:
        return "Pass a trace id, or a log line that contains one, such as trace=4f2a9c1e1b0d4a6f."
    try:
        spans = _spans(settings, scoped, trace_id)
    except ConnectorError as exc:
        return redact(f"Trace read failed: {exc}", configured_secrets(settings))
    if not spans:
        return f"No spans for trace {trace_id} on {scoped}."
    text = _present(query, trace_id, spans)
    return redact(text, configured_secrets(settings))


def _spans(settings: Settings, service: str, trace_id: str) -> list[str]:
    url = _url(settings.trace_url, settings.app_env)
    if settings.trace_url.strip():
        if url is None:
            raise ConnectorError("TRACE_URL must be https, so it was not called.")
        return _remote(settings, url, trace_id)
    if settings.app_env != "local":
        raise ConnectorError("Traces are not configured. Set TRACE_URL.")
    return _local(settings, service, trace_id)


def _remote(settings: Settings, base: str, trace_id: str) -> list[str]:
    headers = {}
    if settings.trace_token:
        headers["Authorization"] = f"Bearer {settings.trace_token}"
    body = request_json_once(
        f"{base}/api/traces/{trace_id}",
        headers=headers,
        timeout=settings.connector_timeout_seconds,
    )
    return _from_jaeger(trace_id, body)


def _from_jaeger(trace_id: str, body: object) -> list[str]:
    data = body.get("data") if isinstance(body, dict) else None
    if not isinstance(data, list) or not data or not isinstance(data[0], dict):
        return []
    trace = data[0]
    processes = trace.get("processes") if isinstance(trace.get("processes"), dict) else {}
    spans = trace.get("spans") if isinstance(trace.get("spans"), list) else []
    lines: list[str] = []
    for span in spans:
        if len(lines) >= _SPAN_CAP:
            break
        if not isinstance(span, dict):
            continue
        line = _span_line(trace_id, span, processes)
        if line:
            lines.append(line)
    return lines


def _span_line(trace_id: str, span: dict, processes: dict) -> str:
    span_id = str(span.get("spanID") or "")[:16]
    if not _BARE.fullmatch(span_id) and not re.fullmatch(r"[0-9a-fA-F]{1,16}", span_id):
        span_id = "unknown"
    process_id = str(span.get("processID") or "")
    process = processes.get(process_id) if isinstance(processes.get(process_id), dict) else {}
    service = str(process.get("serviceName") or "unknown")
    service = " ".join(service.split())[:80] or "unknown"
    operation = " ".join(str(span.get("operationName") or "span").split())[:80] or "span"
    stamp = _stamp(span.get("startTime"))
    error = _error(span)
    mark = "ERROR " if error else ""
    when = f"{stamp} " if stamp else ""
    return f"trace={trace_id} span={span_id} {service} {when}{mark}{operation}".strip()[:_LINE_CAP]


def _error(span: dict) -> bool:
    tags = span.get("tags") if isinstance(span.get("tags"), list) else []
    for tag in tags:
        if not isinstance(tag, dict):
            continue
        key = str(tag.get("key") or "").lower()
        value = tag.get("value")
        if key == "error" and str(value).lower() in {"true", "1"}:
            return True
        if key == "http.status_code":
            try:
                if int(value) >= 500:
                    return True
            except (TypeError, ValueError):
                continue
    operation = str(span.get("operationName") or "").lower()
    return "timeout" in operation or "error" in operation


def _stamp(raw: object) -> str:
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return ""
    if value >= 10**14:
        seconds = value / 1_000_000
    elif value >= 10**11:
        seconds = value / 1_000
    elif value > 0:
        seconds = float(value)
    else:
        return ""
    when = datetime.fromtimestamp(seconds, timezone.utc)
    return when.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def _local(settings: Settings, service: str, trace_id: str) -> list[str]:
    root = settings.trace_dir.resolve()
    path = (root / service / f"{trace_id.lower()}.txt").resolve()
    if not path.is_relative_to(root) or not path.is_file():
        return []
    lines: list[str] = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        text = " ".join(raw.split())
        if not text:
            continue
        lines.append(text[:_LINE_CAP])
        if len(lines) >= _SPAN_CAP:
            break
    return lines


def _present(query: str, trace_id: str, spans: list[str]) -> str:
    if _BARE.fullmatch(query.strip()):
        return "\n".join(spans)
    chosen = _pick(query, trace_id, spans)
    flat = " ".join(query.split())[:400]
    return f"{flat} joins {chosen}"


def _pick(query: str, trace_id: str, spans: list[str]) -> str:
    """The span that shares the log line's words. A tie prefers the other service."""
    log_service = _named_service(query)
    tokens = _tokens(query, trace_id)
    best = spans[0]
    best_rank = (-1, 0)
    for span in spans:
        lowered = span.casefold()
        score = sum(1 for token in tokens if token in lowered)
        other = 1 if log_service and log_service.casefold() not in lowered else 0
        rank = (score, other)
        if rank > best_rank:
            best_rank = rank
            best = span
    return best


def _tokens(text: str, trace_id: str) -> tuple[str, ...]:
    found: list[str] = []
    for raw in _TOKEN.findall(text):
        token = raw.casefold()
        if trace_id.casefold() in token:
            continue
        if len(token) >= 8 and token[0].isdigit() and "t" in token:
            continue
        found.append(token)
    return tuple(found)


def _named_service(text: str) -> str:
    for raw in text.split():
        if require_service(raw):
            return raw
    return ""


def _trace_id(query: str) -> str | None:
    found = _MARK.search(query)
    if found:
        return found.group(1).lower()
    bare = query.strip()
    if _BARE.fullmatch(bare):
        return bare.lower()
    return None


def _url(raw: str, app_env: str) -> str | None:
    text = raw.strip().rstrip("/")
    if not text:
        return None
    authority = text.split("://", 1)[-1].split("/", 1)[0]
    if "@" in authority:
        return None
    if _HTTPS.fullmatch(text):
        return text
    if app_env != "prod" and _LOCAL.fullmatch(text):
        return text
    return None
