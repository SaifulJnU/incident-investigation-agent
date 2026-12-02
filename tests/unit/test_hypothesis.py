from datetime import datetime, timezone
from types import SimpleNamespace

from incident_investigation_agent.domain.evidence import earliest_observed
from incident_investigation_agent.services.hypothesis import (
    MISSING_ALTERNATIVE,
    MISSING_CAUSE,
    build_hypotheses,
)


def _item(item_id: str, summary: str, source: str):
    return SimpleNamespace(id=item_id, summary=summary, source=source)


def test_the_earliest_timestamp_is_the_event_time():
    observed = earliest_observed(
        "2026-09-22T14:03:02Z later\n2026-09-22T14:02:11Z payments-api deploy version=1.42.0"
    )
    assert observed == datetime(2026, 9, 22, 14, 2, 11, tzinfo=timezone.utc)
    assert earliest_observed("no clock in this line") is None


def test_a_cause_without_evidence_stays_low():
    rows = build_hypotheses(
        "Leading cause: the pool is exhausted.\nConfidence: high",
        [_item("11111111-1111-1111-1111-111111111111", "ERROR timeout", "search_logs")],
    )
    assert len(rows) == 1
    assert rows[0].role == "leading"
    assert rows[0].confidence == "low"
    assert rows[0].evidence_ids == ()
    assert rows[0].text.startswith(MISSING_CAUSE)
    assert "pool is exhausted" in rows[0].text


def test_cited_ids_from_two_sources_can_be_high():
    log_id = "11111111-1111-1111-1111-111111111111"
    commit_id = "22222222-2222-2222-2222-222222222222"
    rows = build_hypotheses(
        "\n".join(
            [
                "Impact: checkout returns 500.",
                f"Leading cause: pool size changed with the vault timeout. Evidence id: {log_id} {commit_id}",
                "Alternative: unknown",
                "Confidence: high",
            ]
        ),
        [
            _item(log_id, "2026-09-22T14:02:40Z ERROR vault timeout", "search_logs"),
            _item(commit_id, "abc1234 2026-09-22T14:02:11Z pool size 4", "list_recent_commits"),
        ],
    )
    assert len(rows) == 1
    assert rows[0].confidence == "high"
    assert rows[0].evidence_ids == (log_id, commit_id)
    assert "root cause" not in rows[0].text.lower()
    assert log_id not in rows[0].text


def test_one_source_cannot_be_high_and_an_alternative_is_its_own_row():
    log_id = "11111111-1111-1111-1111-111111111111"
    rows = build_hypotheses(
        "\n".join(
            [
                f"Leading cause: confirmed root cause is the vault. Evidence id: {log_id}",
                "Alternative: version 1.42.0 on the other service.",
                "Confidence: high",
            ]
        ),
        [
            _item(log_id, "ERROR vault timeout", "search_logs"),
            _item("33333333-3333-3333-3333-333333333333", "deploy version=1.42.0", "search_logs"),
        ],
    )
    assert rows[0].confidence == "medium"
    assert rows[0].evidence_ids == (log_id,)
    assert "root cause" not in rows[0].text.lower()
    assert rows[1].role == "alternative"
    assert rows[1].confidence == "medium"
    assert rows[1].evidence_ids == ("33333333-3333-3333-3333-333333333333",)


def test_an_alternative_with_no_match_says_the_evidence_is_missing():
    rows = build_hypotheses(
        "Leading cause: unknown\nAlternative: the database host is down.\nConfidence: high",
        [],
    )
    assert rows[0].text.startswith(MISSING_CAUSE)
    assert rows[1].text.startswith(MISSING_ALTERNATIVE)
    assert rows[1].confidence == "low"
    assert "database host is down" in rows[1].text


def test_a_worker_limit_line_is_not_evidence():
    limit_id = "11111111-1111-1111-1111-111111111111"
    rows = build_hypotheses(
        f"Leading cause: search stopped. Evidence id: {limit_id}\nConfidence: high",
        [_item(limit_id, "This run reached its search limit.", "worker")],
    )
    assert rows[0].evidence_ids == ()
    assert rows[0].confidence == "low"
