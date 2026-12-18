"""Markdown export includes the audit trail and leaves the model transcript out."""

from incident_investigation_agent.services.export import render_markdown


def test_export_includes_status_changes_and_tool_steps() -> None:
    text = render_markdown(
        {
            "title": "Checkout latency",
            "summary": "Vault timeouts after the deploy.",
            "service": "checkout-api",
            "related_services": ["payments-api"],
            "hypotheses": [
                {
                    "role": "leading",
                    "confidence": "high",
                    "text": "Deploy raised vault latency.",
                }
            ],
            "gap": "commit at 02:02, first timeout at 02:07",
            "timeline": [
                {
                    "observed_at": "2026-12-01T02:02:00+00:00",
                    "kind": "deploy",
                    "summary": "1.42.0",
                }
            ],
            "status_changes": [
                {
                    "from_status": "open",
                    "to_status": "investigating",
                    "actor": "alice",
                    "actor_name": "Alice",
                    "changed_at": "2026-12-01T02:10:00+00:00",
                }
            ],
            "steps": [
                {
                    "name": "query_local_metric",
                    "arguments": "checkout-api latency_ms",
                    "status": "completed",
                    "error": "",
                },
                {
                    "name": "search_logs",
                    "arguments": "vault timeout",
                    "status": "failed",
                    "error": "timeout",
                },
            ],
        }
    )

    assert "# Checkout latency" in text
    assert "Also: payments-api" in text
    assert "leading (high): Deploy raised vault latency." in text
    assert "commit at 02:02, first timeout at 02:07" in text
    assert "## Status history" in text
    assert "open → investigating by Alice" in text
    assert "## Tool steps" in text
    assert "query_local_metric (completed): checkout-api latency_ms" in text
    assert "search_logs (failed): vault timeout" in text
    assert "error: timeout" in text
    assert "The model transcript is not stored and is not included." in text


def test_export_empty_audit_sections() -> None:
    text = render_markdown(
        {
            "title": "Empty case",
            "service": "checkout-api",
        }
    )

    assert "No hypothesis is stored." in text
    assert "No gap sentence is stored." in text
    assert "No timeline events are stored." in text
    assert "No status changes are stored." in text
    assert "No tool steps are stored." in text
    assert "The model transcript is not stored and is not included." in text
