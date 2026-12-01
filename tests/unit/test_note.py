from pathlib import Path

import pytest

from incident_investigation_agent.core.config import Settings
from incident_investigation_agent.infrastructure.file_case import CaseStore
from incident_investigation_agent.services.gather import Finding, SearchBatch
from incident_investigation_agent.services.investigation import investigate_text
from incident_investigation_agent.services.report import keep_note

_LIMIT = "This run did not change the service. It only stored this note."


def test_a_note_replaces_a_token_before_it_is_stored():
    note = keep_note(
        "Impact: checkout failed after ghp_abcdefghijklmnopqrst.",
        ("ghp_abcdefghijklmnopqrst",),
    )
    assert note == "Impact: checkout failed after [redacted]."
    assert "ghp_" not in note


def test_a_note_that_claims_this_run_acted_keeps_the_other_lines():
    note = keep_note("Impact: checkout is failing.\nI restarted checkout.")
    assert note == f"Impact: checkout is failing.\nI restarted checkout.\n{_LIMIT}"


def test_advice_to_roll_back_stays_as_written():
    written = "Safest mitigation: roll back the last deploy."
    assert keep_note(written) == written
    assert keep_note("Next checks: we should not have rolled back yet.") == (
        "Next checks: we should not have rolled back yet."
    )


def test_a_tool_call_line_is_dropped():
    note = keep_note("Impact: checkout is failing.\ntool_call restart checkout")
    assert note == f"Impact: checkout is failing.\n{_LIMIT}"
    assert keep_note("<tool>restart</tool>") == _LIMIT


def test_an_empty_note_is_refused():
    with pytest.raises(RuntimeError, match="empty note"):
        keep_note("  \n")


def test_investigate_text_stores_the_limited_note(monkeypatch, tmp_path):
    def fake_gather(_settings, _service, _hint, _started, related=()):
        return SearchBatch("", ())

    def fake_agent(_settings):
        return lambda _note: "Impact: checkout is failing.\nI restarted checkout."

    monkeypatch.setattr("incident_investigation_agent.services.investigation.gather", fake_gather)
    monkeypatch.setattr(
        "incident_investigation_agent.services.investigation.build_note_agent",
        fake_agent,
    )
    monkeypatch.setattr(
        "incident_investigation_agent.services.investigation.message_text",
        lambda value: value,
    )
    report = investigate_text(
        Settings(
            model_provider="ollama",
            ollama_host="http://localhost:11434",
            ollama_model="llama3.1",
            bedrock_model_id="test-model",
            aws_region="us-west-2",
            log_dir=Path("examples/logs"),
            case_dir=tmp_path,
            database_url="sqlite+pysqlite://",
            app_env="local",
            connectors=("local_logs",),
        ),
        CaseStore(tmp_path),
        "Started: 2026-09-22T14:02:00+00:00\n",
        "checkout-api",
    )
    assert report == f"Impact: checkout is failing.\nI restarted checkout.\n{_LIMIT}"
