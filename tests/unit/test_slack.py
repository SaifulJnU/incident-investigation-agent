"""Slack intake maps a configured channel and does not invent a severity."""

from dataclasses import replace
from pathlib import Path

import pytest

from incident_investigation_agent.core.config import Settings
from incident_investigation_agent.services.slack import (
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
        slack_intake_secret="slack-intake-secret",
        slack_channels="CCHECKOUT=checkout-api,CPAY=payments-api",
        slack_severity="sev2",
    )
    values.update(overrides)
    return Settings(**values)


def test_an_unset_secret_leaves_intake_off():
    with pytest.raises(IntakeError) as caught:
        check_secret(_settings(slack_intake_secret=""), "Bearer anything")
    assert caught.value.status == 503


def test_a_wrong_secret_is_refused():
    with pytest.raises(IntakeError) as caught:
        check_secret(_settings(), "Bearer wrong-secret-value")
    assert caught.value.status == 401
    check_secret(_settings(), "Bearer slack-intake-secret")


def test_an_unmapped_channel_is_refused():
    with pytest.raises(IntakeError) as caught:
        case_from_payload(
            _settings(),
            {
                "message_id": "CCHECKOUT:1710000000.000100",
                "channel": "CUNKNOWN",
                "title": "Checkout errors",
                "summary": "HTTP 500s after the deploy.",
            },
        )
    assert "not mapped" in caught.value.detail


def test_the_mapped_channel_and_configured_severity_are_used():
    fields = case_from_payload(
        _settings(),
        {
            "message_id": "CCHECKOUT:1710000000.000100",
            "channel": "CCHECKOUT",
            "title": "Checkout errors",
            "summary": "HTTP 500s after the deploy.",
            "started_at": "2026-09-22T14:02:00Z",
        },
    )
    assert fields["service"] == "checkout-api"
    assert fields["severity"] == "sev2"
    assert fields["slack_message_id"] == "CCHECKOUT:1710000000.000100"


def test_a_missing_severity_is_not_invented():
    with pytest.raises(IntakeError) as caught:
        case_from_payload(
            replace(_settings(), slack_severity=""),
            {
                "message_id": "CCHECKOUT:1710000000.000100",
                "channel": "CCHECKOUT",
                "title": "Checkout errors",
                "summary": "HTTP 500s after the deploy.",
            },
        )
    assert "severity" in caught.value.detail
