"""Alert intake. A webhook opens a case. It does not start a run and does not post back."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from incident_investigation_agent.api.dependencies import get_db
from incident_investigation_agent.api.schemas import IncidentOut
from incident_investigation_agent.core.config import Settings
from incident_investigation_agent.repositories.cases import (
    incident_for_pagerduty,
    incident_for_slack,
    open_incident,
)
from incident_investigation_agent.services import pagerduty, slack

router = APIRouter()


@router.post("/api/intake/pagerduty", response_model=IncidentOut)
def pagerduty_intake(
    body: dict,
    request: Request,
    session: Session = Depends(get_db),
):
    settings: Settings = request.app.state.settings
    try:
        pagerduty.check_secret(settings, request.headers.get("authorization"))
        fields = pagerduty.case_from_payload(settings, body)
    except pagerduty.IntakeError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.detail) from exc
    existing = incident_for_pagerduty(session, fields["pagerduty_incident_id"])
    if existing is not None:
        return existing
    return open_incident(
        session,
        title=fields["title"],
        summary=fields["summary"],
        service=fields["service"],
        severity=fields["severity"],
        started_at=fields["started_at"],
        opened_by="pagerduty",
        opened_by_name="PagerDuty",
        pagerduty_incident_id=fields["pagerduty_incident_id"],
    )


@router.post("/api/intake/slack", response_model=IncidentOut)
def slack_intake(
    body: dict,
    request: Request,
    session: Session = Depends(get_db),
):
    settings: Settings = request.app.state.settings
    try:
        slack.check_secret(settings, request.headers.get("authorization"))
        fields = slack.case_from_payload(settings, body)
    except slack.IntakeError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.detail) from exc
    existing = incident_for_slack(session, fields["slack_message_id"])
    if existing is not None:
        return existing
    return open_incident(
        session,
        title=fields["title"],
        summary=fields["summary"],
        service=fields["service"],
        severity=fields["severity"],
        started_at=fields["started_at"],
        opened_by="slack",
        opened_by_name="Slack",
        slack_message_id=fields["slack_message_id"],
    )
