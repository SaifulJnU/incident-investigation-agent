"""PagerDuty intake maps a configured service and does not invent a severity."""

from dataclasses import replace
from pathlib import Path

import pytest

from incident_investigation_agent.core.config import Settings
from incident_investigation_agent.services.pagerduty import (
    IntakeError,
    case_from_payload,
    check_secret,
)


def _settings(**overrides) -> Settings:
    values = dict(
        model_provider="ollama",
        ollama_host="http://localhost:11434",
        ollama_model="llama3.1",
        bedrock_model_id="test-model",
        aws_region="us-west-2",
        log_dir=Path("examples/logs"),
        case_dir=Path(".case"),
        database_url="sqlite+pysqlite://",
        pagerduty_intake_secret="pagerduty-intake-secret",
        pagerduty_services="PDCHECKOUT=checkout-api,PDPAY=payments-api",
        pagerduty_severity="sev2",
    )
    values.update(overrides)
    return Settings(**values)


def test_an_unset_secret_leaves_intake_off():
    with pytest.raises(IntakeError) as caught:
        check_secret(_settings(pagerduty_intake_secret=""), "Bearer anything")
    assert caught.value.status == 503


def test_a_wrong_secret_is_refused():
    with pytest.raises(IntakeError) as caught:
        check_secret(_settings(), "Bearer wrong-secret-value")
    assert caught.value.status == 401
    check_secret(_settings(), "Bearer pagerduty-intake-secret")


def test_an_unmapped_service_is_refused():
    with pytest.raises(IntakeError) as caught:
        case_from_payload(
            _settings(),
            {
                "incident_id": "PABC123",
                "pagerduty_service": "PDUNKNOWN",
                "title": "Checkout errors",
                "summary": "HTTP 500s after the deploy.",
            },
        )
    assert "not mapped" in caught.value.detail


def test_the_mapped_service_and_configured_severity_are_used():
    fields = case_from_payload(
        _settings(),
        {
            "incident_id": "PABC123",
            "pagerduty_service": "PDCHECKOUT",
            "title": "Checkout errors",
            "summary": "HTTP 500s after the deploy.",
            "started_at": "2026-09-22T14:02:00Z",
        },
    )
    assert fields["service"] == "checkout-api"
    assert fields["severity"] == "sev2"
    assert fields["pagerduty_incident_id"] == "PABC123"


def test_a_missing_severity_is_not_invented():
    with pytest.raises(IntakeError) as caught:
        case_from_payload(
            replace(_settings(), pagerduty_severity=""),
            {
                "incident_id": "PABC123",
                "pagerduty_service": "PDCHECKOUT",
                "title": "Checkout errors",
                "summary": "HTTP 500s after the deploy.",
            },
        )
    assert "severity" in caught.value.detail
