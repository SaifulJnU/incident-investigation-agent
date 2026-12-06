from types import SimpleNamespace
from uuid import UUID

import pytest
from pydantic import ValidationError

from incident_investigation_agent.services.agent import _ask
from incident_investigation_agent.services.hypothesis import build_hypotheses
from incident_investigation_agent.services.report import (
    InvestigationReport,
    keep_note,
    note_from_result,
)
from strands.types.exceptions import StructuredOutputException

_LOG = UUID("11111111-1111-1111-1111-111111111111")
_CHANGE = UUID("22222222-2222-2222-2222-222222222222")


def _report(**overrides) -> dict:
    values = dict(
        impact="Checkout returns 500.",
        leading_cause="The card vault timed out after the pool change.",
        evidence_ids=[_LOG],
        alternative="The database host is down.",
        confidence="high",
        next_checks="Read the vault span.",
        safest_mitigation="Roll back the payments deploy.",
    )
    values.update(overrides)
    return values


def test_a_report_without_an_evidence_id_is_rejected():
    with pytest.raises(ValidationError, match="evidence id"):
        InvestigationReport(**_report(evidence_ids=[]))
    with pytest.raises(ValidationError, match="evidence_ids"):
        body = _report()
        del body["evidence_ids"]
        InvestigationReport(**body)


def test_a_report_rejects_an_id_that_is_not_an_evidence_id():
    with pytest.raises(ValidationError):
        InvestigationReport(**_report(evidence_ids=["not-an-id"]))


def test_a_valid_report_becomes_the_note_and_keeps_the_checks():
    report = InvestigationReport(
        **_report(alternative_evidence_ids=[_CHANGE], leading_cause="I restarted checkout after the vault timeout.")
    )
    note = keep_note(report.as_note())
    assert f"Evidence id: {_LOG}" in note
    assert f"Evidence id: {_CHANGE}" in note
    assert "This run did not change the service." in note
    rows = build_hypotheses(
        note,
        [
            SimpleNamespace(id=str(_LOG), summary="ERROR vault timeout", source="search_logs"),
            SimpleNamespace(id=str(_CHANGE), summary="abc1234 pool", source="list_recent_commits"),
        ],
    )
    assert rows[0].evidence_ids == (str(_LOG),)
    assert rows[1].evidence_ids == (str(_CHANGE),)


def test_prose_is_stored_when_the_last_step_is_not_a_report():
    text = note_from_result(SimpleNamespace(structured_output=None, message={"content": [{"text": "Impact: checkout is failing."}]}))
    assert text == "Impact: checkout is failing."


def test_a_rejected_report_keeps_the_labeled_lines():
    class Agent:
        messages = [
            {
                "role": "assistant",
                "content": [{"text": "Impact: checkout is failing.\nLeading cause: the evidence is missing."}],
            }
        ]

        def __call__(self, prompt, **kwargs):
            raise StructuredOutputException("missing evidence id")

    note = _ask(Agent(), "Write the note.")
    assert note.startswith("Impact: checkout is failing.")
    assert "evidence is missing" in note


def test_an_empty_rejection_fails_the_run():
    class Agent:
        messages = []

        def __call__(self, prompt, **kwargs):
            raise StructuredOutputException("missing evidence id")

    with pytest.raises(RuntimeError, match="empty note"):
        _ask(Agent(), "Write the note.")
