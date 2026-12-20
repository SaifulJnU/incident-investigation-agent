"""Open a case from a PagerDuty incident. Does not call PagerDuty and does not investigate."""

from __future__ import annotations

import hmac
import re
from datetime import datetime, timezone

from incident_investigation_agent.core.config import Settings
from incident_investigation_agent.infrastructure.connectors.mapping import mapped_target, require_service

_INCIDENT = re.compile(r"^[A-Za-z0-9]{1,40}$")
_SEVERITY = frozenset({"sev1", "sev2", "sev3", "sev4"})


class IntakeError(Exception):
    """The webhook cannot open a case. The message is safe to return."""

    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status = status
        self.detail = detail


def intake_ready(settings: Settings) -> None:
    if not settings.pagerduty_intake_secret:
        raise IntakeError(503, "PagerDuty intake is not configured.")
    if not settings.pagerduty_services:
        raise IntakeError(503, "PagerDuty intake needs PAGERDUTY_SERVICES.")


def check_secret(settings: Settings, authorization: str | None) -> None:
    intake_ready(settings)
    token = _bearer(authorization)
    expected = settings.pagerduty_intake_secret
    try:
        accepted = bool(token) and hmac.compare_digest(token, expected)
    except (TypeError, ValueError):
        accepted = False
    if not accepted:
        raise IntakeError(401, "PagerDuty intake was not accepted.")


def case_from_payload(settings: Settings, body: dict) -> dict:
    """Map one webhook body to a case. An unmapped service is refused."""
    incident_id = str(body.get("incident_id") or "").strip()
    if not _INCIDENT.fullmatch(incident_id):
        raise IntakeError(422, "incident_id is required.")
    pagerduty_service = str(body.get("pagerduty_service") or "").strip()
    if not pagerduty_service:
        raise IntakeError(422, "pagerduty_service is required.")
    service = mapped_target(settings.pagerduty_services, pagerduty_service)
    if not service or require_service(service) is None:
        raise IntakeError(422, "That PagerDuty service is not mapped.")
    title = str(body.get("title") or "").strip()
    summary = str(body.get("summary") or "").strip()
    if not title or not summary:
        raise IntakeError(422, "title and summary are required.")
    severity = _severity(settings, body.get("severity"))
    started = _started(body.get("started_at"))
    return {
        "pagerduty_incident_id": incident_id,
        "title": title[:200],
        "summary": summary,
        "service": service,
        "severity": severity,
        "started_at": started,
    }


def _severity(settings: Settings, raw) -> str:
    text = str(raw or "").strip().lower()
    if text in _SEVERITY:
        return text
    configured = settings.pagerduty_severity.strip().lower()
    if configured in _SEVERITY:
        return configured
    raise IntakeError(422, "severity must be sev1, sev2, sev3, or sev4.")


def _started(raw) -> datetime:
    if raw is None or str(raw).strip() == "":
        return datetime.now(timezone.utc)
    text = str(raw).strip().replace("Z", "+00:00")
    try:
        value = datetime.fromisoformat(text)
    except ValueError as exc:
        raise IntakeError(422, "started_at must be a timestamp.") from exc
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value


def _bearer(authorization: str | None) -> str:
    if not authorization:
        return ""
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer":
        return ""
    return token.strip()
