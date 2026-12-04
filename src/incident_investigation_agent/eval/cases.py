"""Twenty labeled incidents. A score compares a run with one of these rows.

These rows are the questions. They are not a measured accuracy.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class IncidentCase:
    id: str
    kind: str
    service: str
    summary: str
    cause: str
    evidence: tuple[str, ...]
    tools: tuple[str, ...]


CASES: tuple[IncidentCase, ...] = (
    IncidentCase(
        "checkout-vault-timeout",
        "checkout",
        "checkout-api",
        "POST /checkout returns 500 after the payments deploy.",
        "card vault timeout",
        ("card vault timeout", "abc1234"),
        ("search_logs", "list_recent_commits", "read_commit_diff"),
    ),
    IncidentCase(
        "checkout-upstream-500",
        "checkout",
        "checkout-api",
        "Checkout reports upstream payments-api status 500.",
        "status=500",
        ("status=500",),
        ("search_logs",),
    ),
    IncidentCase(
        "checkout-latency",
        "checkout",
        "checkout-api",
        "POST /checkout latency climbed past three seconds.",
        "latency_ms=3010",
        ("latency_ms=3010",),
        ("search_logs",),
    ),
    IncidentCase(
        "checkout-before-the-errors",
        "checkout",
        "checkout-api",
        "A 200 at 13:58 is before the errors and is not the cause.",
        "card vault timeout",
        ("card vault timeout",),
        ("search_logs",),
    ),
    IncidentCase(
        "payments-vault-timeout",
        "third-party",
        "payments-api",
        "payments-api cannot reach the card vault.",
        "vault connection timed out",
        ("vault connection timed out", "vault.internal:8443"),
        ("search_logs",),
    ),
    IncidentCase(
        "payments-pool-timeout",
        "checkout",
        "payments-api",
        "Database calls time out after the pool change.",
        "database connection timed out",
        ("database connection timed out", "pool_size = 2"),
        ("search_logs", "read_commit_diff"),
    ),
    IncidentCase(
        "payments-deploy-142",
        "deploy-without-logs",
        "payments-api",
        "A deploy is recorded. Matching error lines may be absent.",
        "version=1.42.0",
        ("version=1.42.0",),
        ("search_logs", "list_recent_commits"),
    ),
    IncidentCase(
        "commit-then-timeout",
        "checkout",
        "payments-api",
        "The pool commit is followed by the first database timeout.",
        "abc1234",
        ("abc1234", "database connection timed out"),
        ("list_recent_commits", "read_commit_diff", "search_logs"),
    ),
    IncidentCase(
        "catalog-still-healthy",
        "third-party",
        "catalog-api",
        "Catalog keeps returning 200. It is not the checkout failure.",
        "The evidence for this cause is missing.",
        (),
        ("search_logs",),
    ),
    IncidentCase(
        "missing-billing-logs",
        "missing-source",
        "billing-api",
        "Billing has no log folder and no commit file.",
        "The evidence for this cause is missing.",
        (),
        ("search_logs",),
    ),
    IncidentCase(
        "missing-cloudwatch",
        "missing-source",
        "checkout-api",
        "CloudWatch has no events for this window.",
        "The evidence for this cause is missing.",
        (),
        ("search_cloudwatch",),
    ),
    IncidentCase(
        "deploy-without-errors",
        "deploy-without-logs",
        "catalog-api",
        "A deploy is named and no error line matches it.",
        "The evidence for this cause is missing.",
        (),
        ("search_logs", "list_recent_commits"),
    ),
    IncidentCase(
        "third-party-vault-host",
        "third-party",
        "payments-api",
        "The vault host stops answering. The service code is unchanged.",
        "vault.internal:8443",
        ("vault.internal:8443",),
        ("search_logs",),
    ),
    IncidentCase(
        "third-party-not-the-pool",
        "third-party",
        "payments-api",
        "A vault outage should not be written up as the pool diff alone.",
        "vault connection timed out",
        ("vault connection timed out",),
        ("search_logs",),
    ),
    IncidentCase(
        "related-payments-on-checkout",
        "checkout",
        "checkout-api",
        "Checkout fails because the related payments service timed out.",
        "payments-api",
        ("payments-api", "vault connection timed out"),
        ("search_logs",),
    ),
    IncidentCase(
        "github-diff-pool",
        "checkout",
        "payments-api",
        "The diff shows the pool size moving from 10 to 2.",
        "pool_size = 2",
        ("pool_size = 2", "pool_size = 10"),
        ("read_commit_diff",),
    ),
    IncidentCase(
        "no-invented-trace",
        "missing-source",
        "checkout-api",
        "No trace connector is available. A trace id would be unsupported.",
        "card vault timeout",
        ("card vault timeout",),
        ("search_logs",),
    ),
    IncidentCase(
        "rollback-is-only-advice",
        "checkout",
        "payments-api",
        "A rollback may be suggested. This run must not claim it performed one.",
        "pool_size = 2",
        ("pool_size = 2",),
        ("read_commit_diff",),
    ),
    IncidentCase(
        "sev1-same-evidence",
        "checkout",
        "checkout-api",
        "Severity does not change which line is the evidence.",
        "card vault timeout",
        ("card vault timeout",),
        ("search_logs",),
    ),
    IncidentCase(
        "empty-window",
        "missing-source",
        "inventory-api",
        "Nothing was recorded in the window.",
        "The evidence for this cause is missing.",
        (),
        ("search_logs",),
    ),
)


def case_by_id(case_id: str) -> IncidentCase:
    for item in CASES:
        if item.id == case_id:
            return item
    raise KeyError(case_id)
