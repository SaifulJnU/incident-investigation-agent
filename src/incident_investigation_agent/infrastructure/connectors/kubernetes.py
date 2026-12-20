"""Read Kubernetes events and pod status for the case service. Does not change the cluster."""

from __future__ import annotations

import re
from datetime import datetime

from strands import tool

from incident_investigation_agent.core.config import Settings
from incident_investigation_agent.infrastructure.connectors.http import ConnectorError, request_json_once
from incident_investigation_agent.infrastructure.connectors.mapping import mapped_target, require_service
from incident_investigation_agent.infrastructure.logs import scoped_log_dir
from incident_investigation_agent.infrastructure.redact import configured_secrets, redact

_HTTPS = re.compile(
    r"^https://[A-Za-z0-9.-]+(?::[0-9]+)?(?:/[A-Za-z0-9._~:/?#\[\]@!$&'()*+,;=%-]*)?$"
)
_LOCAL = re.compile(r"^http://(?:127\.0\.0\.1|localhost)(?::[0-9]+)?(?:/.*)?$")
_NAMESPACE = re.compile(r"^[a-z0-9](?:[-a-z0-9]{0,61}[a-z0-9])?$")
_STAMP = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z\b")
_EVENT_CAP = 12
_POD_CAP = 8
_LINE_CAP = 400


def tools_for(settings: Settings, service: str | None):
    @tool(name="read_kubernetes_events")
    def read_events() -> str:
        """Read Kubernetes events and pod status for this case's service. Read-only."""
        return read_kubernetes_events(settings, service)

    return [read_events]


def read_kubernetes_events(
    settings: Settings,
    service: str | None,
    limit: int = 20,
    started_at: datetime | None = None,
) -> str:
    """Events and pods for one service. The call does not restart, scale, or delete."""
    del limit, started_at
    scoped = require_service(service)
    if scoped is None:
        return "No service is set on this case, so Kubernetes was not read."
    try:
        text = _events(settings, scoped)
    except ConnectorError as exc:
        return redact(f"Kubernetes read failed: {exc}", configured_secrets(settings))
    return redact(text, configured_secrets(settings))


def _events(settings: Settings, service: str) -> str:
    url = _url(settings.kubernetes_url, settings.app_env)
    if settings.kubernetes_url.strip():
        if url is None:
            raise ConnectorError("KUBERNETES_URL must be https, so it was not called.")
        return _remote(settings, url, service)
    if settings.app_env != "local":
        raise ConnectorError("Kubernetes is not configured. Set KUBERNETES_URL.")
    return _local(settings, service)


def _local(settings: Settings, service: str) -> str:
    try:
        path = scoped_log_dir(settings.k8s_dir, service) / "events.txt"
    except ValueError:
        return f"Invalid service name {service!r}. Kubernetes was not read."
    if not path.is_file():
        return f"No Kubernetes events for {service}."
    lines: list[str] = []
    omitted = False
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = " ".join(raw.split())
        if not line or _STAMP.match(line) is None:
            continue
        if len(lines) == _EVENT_CAP:
            omitted = True
            break
        lines.append(line[:_LINE_CAP])
    if not lines:
        return f"No Kubernetes events for {service}."
    if omitted:
        lines.append(f"One more event for {service} was left off.")
    return "\n".join(lines)


def _remote(settings: Settings, base: str, service: str) -> str:
    namespace = _namespace(settings, service)
    if namespace is None:
        return f"Kubernetes has no namespace for {service}. Set KUBERNETES_NAMESPACES."
    headers = {}
    if settings.kubernetes_token:
        headers["Authorization"] = f"Bearer {settings.kubernetes_token}"
    timeout = settings.connector_timeout_seconds
    events = request_json_once(
        f"{base}/api/v1/namespaces/{namespace}/events",
        headers=headers,
        timeout=timeout,
    )
    lines = _event_lines(events, service)
    try:
        pods = request_json_once(
            f"{base}/api/v1/namespaces/{namespace}/pods",
            headers=headers,
            timeout=timeout,
        )
        lines.extend(_pod_lines(pods, service))
    except ConnectorError as exc:
        lines.append(f"Pod list failed: {exc}")
    if not lines:
        return f"No Kubernetes events for {service}."
    return "\n".join(lines)


def _event_lines(body: object, service: str) -> list[str]:
    items = _items(body)
    lines: list[str] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        stamp = _stamp(item.get("lastTimestamp") or item.get("eventTime") or "")
        reason = _word(item.get("reason"))
        kind = _word((item.get("involvedObject") or {}).get("kind") if isinstance(item.get("involvedObject"), dict) else "")
        name = _word((item.get("involvedObject") or {}).get("name") if isinstance(item.get("involvedObject"), dict) else "")
        message = " ".join(str(item.get("message") or "").split())[:_LINE_CAP]
        if not stamp and not reason and not message:
            continue
        parts = [part for part in (stamp, service, "event", kind, name, reason, message) if part]
        lines.append(" ".join(parts)[:_LINE_CAP])
        if len(lines) == _EVENT_CAP:
            break
    return lines


def _pod_lines(body: object, service: str) -> list[str]:
    items = _items(body)
    lines: list[str] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        meta = item.get("metadata") if isinstance(item.get("metadata"), dict) else {}
        status = item.get("status") if isinstance(item.get("status"), dict) else {}
        name = _word(meta.get("name"))
        phase = _word(status.get("phase"))
        restarts = _restarts(status.get("containerStatuses"))
        if not name:
            continue
        lines.append(f"{service} pod {name} phase={phase or 'unknown'} restarts={restarts}")
        if len(lines) == _POD_CAP:
            break
    return lines


def _items(body: object) -> list:
    if not isinstance(body, dict):
        return []
    items = body.get("items")
    return items if isinstance(items, list) else []


def _restarts(statuses: object) -> int:
    if not isinstance(statuses, list):
        return 0
    total = 0
    for row in statuses:
        if isinstance(row, dict):
            try:
                total += int(row.get("restartCount") or 0)
            except (TypeError, ValueError):
                continue
    return total


def _stamp(raw: object) -> str:
    text = str(raw or "").strip()
    if text.endswith("Z") and "T" in text:
        return text[:32]
    return text[:32]


def _word(raw: object) -> str:
    text = " ".join(str(raw or "").split())
    return text[:80]


def _namespace(settings: Settings, service: str) -> str | None:
    mapped = mapped_target(settings.kubernetes_namespaces, service)
    name = mapped or service
    if _NAMESPACE.fullmatch(name):
        return name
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
