"""Open a case from a Slack channel message. Does not post to Slack and does not investigate."""

from __future__ import annotations

import hmac
import re
from datetime import datetime, timezone

from incident_investigation_agent.core.config import Settings
from incident_investigation_agent.infrastructure.connectors.mapping import mapped_target, require_service

_MESSAGE = re.compile(r"^[A-Za-z0-9._:-]{1,80}$")
_SEVERITY = frozenset({"sev1", "sev2", "sev3", "sev4"})


class IntakeError(Exception):
    """The webhook cannot open a case. The message is safe to return."""

    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status = status
        self.detail = detail


def intake_ready(settings: Settings) -> None:
    if not settings.slack_intake_secret:
        raise IntakeError(503, "Slack intake is not configured.")
    if not settings.slack_channels:
        raise IntakeError(503, "Slack intake needs SLACK_CHANNELS.")


def check_secret(settings: Settings, authorization: str | None) -> None:
    intake_ready(settings)
    token = _bearer(authorization)
    expected = settings.slack_intake_secret
    try:
        accepted = bool(token) and hmac.compare_digest(token, expected)
    except (TypeError, ValueError):
        accepted = False
    if not accepted:
        raise IntakeError(401, "Slack intake was not accepted.")


def case_from_payload(settings: Settings, body: dict) -> dict:
    """Map one channel message to a case. An unmapped channel is refused."""
    message_id = str(body.get("message_id") or "").strip()
    if not _MESSAGE.fullmatch(message_id):
        raise IntakeError(422, "message_id is required.")
    channel = str(body.get("channel") or "").strip()
    if not channel:
        raise IntakeError(422, "channel is required.")
    service = mapped_target(settings.slack_channels, channel)
    if not service or require_service(service) is None:
        raise IntakeError(422, "That Slack channel is not mapped.")
    title = str(body.get("title") or "").strip()
    summary = str(body.get("summary") or "").strip()
    if not title or not summary:
        raise IntakeError(422, "title and summary are required.")
    severity = _severity(settings, body.get("severity"))
    started = _started(body.get("started_at"))
    return {
        "slack_message_id": message_id,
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
    configured = settings.slack_severity.strip().lower()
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
