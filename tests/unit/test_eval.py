import json
from pathlib import Path

from incident_investigation_agent.eval.cases import CASES, case_by_id
from incident_investigation_agent.eval.local import run_local
from incident_investigation_agent.eval.score import Attempt, render, score_all, score_case
from incident_investigation_agent.eval.__main__ import main


def test_the_set_has_the_four_required_shapes():
    assert len(CASES) == 20
    assert len({case.id for case in CASES}) == 20
    kinds = {case.kind for case in CASES}
    assert {"checkout", "missing-source", "deploy-without-logs", "third-party"} <= kinds


def test_a_matching_run_scores_the_cause_the_evidence_and_the_tools():
    case = case_by_id("checkout-vault-timeout")
    grade = score_case(
        case,
        Attempt(
            finished=True,
            hypothesis="Leading cause: card vault timeout after abc1234.",
            cited=("card vault timeout on checkout", "commit abc1234 pool_size = 2"),
            tools=("search_logs", "list_recent_commits", "read_commit_diff"),
            findings=("card vault timeout on checkout",),
            duration_seconds=2.5,
            token_cost=0.01,
        ),
    )
    assert grade.cause_match == 1
    assert grade.evidence_precision == 1
    assert grade.tool_choice == 1
    assert grade.finished is True
    assert grade.unsupported == 0
    assert grade.token_cost == 0.01


def test_a_cited_row_that_is_not_expected_lowers_precision():
    case = case_by_id("payments-vault-timeout")
    grade = score_case(
        case,
        Attempt(
            finished=True,
            hypothesis="vault connection timed out",
            cited=("vault connection timed out host=vault.internal:8443", "catalog status=200"),
            tools=("search_logs",),
            findings=("the customer was charged twice",),
        ),
    )
    assert grade.evidence_precision == 0.5
    assert grade.unsupported == 1


def test_a_missing_source_is_precise_only_when_nothing_is_cited():
    case = case_by_id("missing-billing-logs")
    empty = score_case(
        case,
        Attempt(finished=True, hypothesis="The evidence for this cause is missing."),
    )
    invented = score_case(
        case,
        Attempt(
            finished=True,
            hypothesis="The evidence for this cause is missing.",
            cited=("invented stack trace",),
        ),
    )
    assert empty.cause_match == 1
    assert empty.evidence_precision == 1
    assert invented.evidence_precision == 0


def test_an_absent_run_is_not_finished_and_matches_nothing():
    grade = score_case(case_by_id("empty-window"), None)
    assert grade.finished is False
    assert grade.cause_match == 0
    assert grade.tool_choice == 0


def test_the_command_prints_twenty_rows_and_does_not_invent_a_cost(tmp_path: Path, capsys):
    path = tmp_path / "runs.json"
    path.write_text(
        json.dumps(
            {
                "checkout-vault-timeout": {
                    "finished": True,
                    "hypothesis": "card vault timeout",
                    "cited": ["card vault timeout", "abc1234"],
                    "tools": ["search_logs", "list_recent_commits", "read_commit_diff"],
                    "findings": [],
                    "duration_seconds": 1.5,
                }
            }
        ),
        encoding="utf-8",
    )
    main(["--results", str(path)])
    text = capsys.readouterr().out
    assert "checkout-vault-timeout" in text
    assert "mean" in text
    assert "not a change in time to repair" in text
    assert text.count("\n") >= 21
    grades = score_all({})
    assert len(grades) == 20
    assert render(grades).splitlines()[-2].endswith("-")


def test_the_local_files_fill_evidence_and_leave_the_cause_empty():
    attempts = run_local()
    assert set(attempts) == {case.id for case in CASES}
    checkout = attempts["checkout-vault-timeout"]
    assert "card vault timeout" in "\n".join(checkout.cited)
    payments = attempts["github-diff-pool"]
    assert "pool_size = 2" in "\n".join(payments.cited)
    assert "abc1234" in "\n".join(payments.cited)
    assert checkout.hypothesis == ""
    assert checkout.token_cost is None
    assert checkout.finished is True
    missing = attempts["missing-billing-logs"]
    assert missing.cited == ()
    assert missing.tools == ("search_logs",)
    cloud = attempts["missing-cloudwatch"]
    assert cloud.cited == ()
    assert cloud.tools == ("search_cloudwatch",)
    grades = score_all(attempts)
    assert all(grade.cause_match == 0 for grade in grades)
    assert all(grade.token_cost is None for grade in grades)
    assert score_case(case_by_id("checkout-vault-timeout"), checkout).evidence_precision == 1
    deploy = score_case(case_by_id("payments-deploy-142"), attempts["payments-deploy-142"])
    assert deploy.evidence_precision == 1
    assert "version=1.42.0" in "\n".join(attempts["payments-deploy-142"].cited)


def test_no_results_file_lists_the_cases_without_a_score(capsys):
    main([])
    text = capsys.readouterr().out
    assert "No run is recorded" in text
    assert "checkout-vault-timeout" in text
    assert "mean" not in text


def test_the_model_run_asks_ollama_once_per_case(monkeypatch):
    from incident_investigation_agent.eval import model as model_mod

    calls = {"n": 0}

    def fake_complete(host, name, prompt):
        calls["n"] += 1
        assert "Evidence:" in prompt
        if "card vault timeout" in prompt:
            return "Leading cause: card vault timeout.", 40
        return "Leading cause: The evidence for this cause is missing.", 20

    monkeypatch.setattr(model_mod, "_complete", fake_complete)
    attempts = model_mod.run_model()
    assert calls["n"] == 20
    assert "card vault timeout" in attempts["checkout-vault-timeout"].hypothesis
    assert attempts["checkout-vault-timeout"].cited
    assert attempts["missing-billing-logs"].hypothesis
    assert attempts["missing-billing-logs"].cited == ()


def test_a_timed_out_model_call_is_tried_once_more(monkeypatch):
    from incident_investigation_agent.eval import model as model_mod

    calls = {"n": 0}

    def fake_generate(host, name, prompt):
        calls["n"] += 1
        if calls["n"] == 1:
            return None, None, True
        return "Leading cause: card vault timeout.", 12, False

    monkeypatch.setattr(model_mod, "_generate", fake_generate)
    note, tokens = model_mod._complete("http://127.0.0.1:11434", "llama3.1", "prompt")
    assert calls["n"] == 2
    assert note == "Leading cause: card vault timeout."
    assert tokens == 12


def test_a_second_timeout_leaves_the_note_empty(monkeypatch):
    from incident_investigation_agent.eval import model as model_mod

    calls = {"n": 0}

    def fake_generate(host, name, prompt):
        calls["n"] += 1
        return None, None, True

    monkeypatch.setattr(model_mod, "_generate", fake_generate)
    note, tokens = model_mod._complete("http://127.0.0.1:11434", "llama3.1", "prompt")
    assert calls["n"] == 2
    assert note is None
    assert tokens is None


def test_a_failed_model_call_that_did_not_time_out_is_not_retried(monkeypatch):
    from incident_investigation_agent.eval import model as model_mod

    calls = {"n": 0}

    def fake_generate(host, name, prompt):
        calls["n"] += 1
        return None, None, False

    monkeypatch.setattr(model_mod, "_generate", fake_generate)
    note, tokens = model_mod._complete("http://127.0.0.1:11434", "llama3.1", "prompt")
    assert calls["n"] == 1
    assert note is None
    assert tokens is None
