from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

from incident_investigation_agent.core.config import Settings
from incident_investigation_agent.infrastructure.connectors.github import list_commits, read_commit
from incident_investigation_agent.services.timeline import align_note, events_from, gap_sentence


def test_the_sample_log_commit_and_diff_share_one_gap():
    checkout = Path("examples/logs/checkout-api/api.log").read_text(encoding="utf-8")
    payments = Path("examples/logs/payments-api/api.log").read_text(encoding="utf-8")
    diff = Path("examples/changes/payments-api/abc1234.diff").read_text(encoding="utf-8")
    events = events_from(
        [
            SimpleNamespace(id="1", kind="log", source="search_logs", summary=checkout, observed_at=""),
            SimpleNamespace(id="2", kind="log", source="search_logs", summary=payments, observed_at=""),
            SimpleNamespace(id="3", kind="change", source="read_commit_diff", summary=diff, observed_at=""),
        ]
    )
    assert [item.kind for item in events if item.kind != "other"][:2] == ["change", "error"]
    assert gap_sentence(events) == (
        "commit abc1234 at 14:02:00 UTC, first database timeout at 14:02:40 UTC."
    )
    assert "pool_size = 2" in diff


def test_a_different_gap_line_is_replaced():
    sentence = "commit abc1234 at 14:02:00 UTC, first database timeout at 14:02:40 UTC."
    note = align_note(
        "Leading cause: the pool changed.\nGap: commit abc1234 at 02:02, first timeout at 09:00.",
        sentence,
    )
    assert "09:00" not in note
    assert f"Gap: {sentence}" in note
    assert "Leading cause: the pool changed." in note


def test_an_empty_clock_adds_no_gap():
    assert gap_sentence([]) is None
    assert align_note("Leading cause: unknown.", None) == "Leading cause: unknown."


def test_a_local_diff_is_capped_and_stays_on_that_service(tmp_path):
    service = tmp_path / "payments-api"
    service.mkdir()
    (service / "commits.txt").write_text(
        "local/payments-api abc1234 2026-09-22T14:02:00Z set the pool size\n",
        encoding="utf-8",
    )
    (service / "abc1234.diff").write_text("x" * 2000, encoding="utf-8")
    settings = _settings(tmp_path)
    listed = list_commits(settings, "payments-api")
    assert "abc1234" in listed
    diff = read_commit(settings, "payments-api", "abc1234")
    assert diff.endswith("Diff truncated.")
    assert len(diff) < 2000
    assert "No diff" in read_commit(settings, "checkout-api", "abc1234")
    assert read_commit(settings, "payments-api", "../secrets") == (
        "Commit sha must be 7 to 40 hex characters."
    )


def test_github_reads_a_capped_patch(monkeypatch):
    def fake(url, method="GET", headers=None, payload=None, timeout=15):
        assert url.endswith("/repos/acme/payments-api/commits/abc1234")
        assert headers["Authorization"] == "Bearer gh-secret"
        return {
            "sha": "abc1234def",
            "commit": {
                "message": "set the pool size",
                "author": {"date": "2026-09-22T14:02:00Z"},
            },
            "files": [
                {"filename": "src/pool.py", "patch": "pool_size = 2\n" + ("y" * 500)},
                {"filename": "README", "patch": ""},
            ],
        }

    monkeypatch.setattr(
        "incident_investigation_agent.infrastructure.connectors.github.request_json",
        fake,
    )
    result = read_commit(
        _settings(Path("."), app_env="prod", github_token="gh-secret", github_org="acme"),
        "payments-api",
        "abc1234",
    )
    assert "2026-09-22T14:02:00Z" in result
    assert "src/pool.py" in result
    assert "pool_size = 2" in result
    assert "gh-secret" not in result
    assert "README" not in result


def _settings(change_dir: Path, **overrides) -> Settings:
    values = dict(
        model_provider="ollama",
        ollama_host="http://localhost:11434",
        ollama_model="llama3.1",
        bedrock_model_id="test-model",
        aws_region="us-west-2",
        log_dir=change_dir,
        change_dir=change_dir,
        case_dir=change_dir,
        database_url="sqlite+pysqlite://",
        app_env="local",
        connectors=("github",),
    )
    values.update(overrides)
    return Settings(**values)
