"""Markdown for one case, built from the hypothesis rows, the timeline, and the audit trail."""

from __future__ import annotations


def render_markdown(detail: dict) -> str:
    """The note a person can copy. It does not include a way to change the service.

    Status changes and tool steps are the audit trail. The model transcript is not stored
    and is not part of this export.
    """
    lines = [f"# {detail.get('title') or 'Case'}", ""]
    summary = str(detail.get("summary") or "").strip()
    if summary:
        lines.extend([summary, ""])
    lines.append(f"Service: {detail.get('service') or ''}")
    related = detail.get("related_services") or []
    if related:
        lines.append("Also: " + ", ".join(related))
    lines.append("")
    hypotheses = detail.get("hypotheses") or []
    lines.append("## Hypotheses")
    if hypotheses:
        for row in hypotheses:
            lines.append(
                f"- {row.get('role')} ({row.get('confidence')}): {row.get('text')}"
            )
    else:
        lines.append("No hypothesis is stored.")
    lines.append("")
    gap = str(detail.get("gap") or "").strip()
    lines.append("## Gap")
    lines.append(gap or "No gap sentence is stored.")
    lines.append("")
    lines.append("## Timeline")
    events = detail.get("timeline") or []
    if events:
        for event in events:
            lines.append(
                f"- {event.get('observed_at')} {event.get('kind')}: {event.get('summary')}"
            )
    else:
        lines.append("No timeline events are stored.")
    lines.append("")
    lines.append("## Status history")
    changes = detail.get("status_changes") or []
    if changes:
        for change in changes:
            who = change.get("actor_name") or change.get("actor") or "operator"
            lines.append(
                f"- {change.get('changed_at')} {change.get('from_status')} → "
                f"{change.get('to_status')} by {who}"
            )
    else:
        lines.append("No status changes are stored.")
    lines.append("")
    lines.append("## Tool steps")
    steps = detail.get("steps") or []
    if steps:
        for step in steps:
            label = f"- {step.get('name')} ({step.get('status')})"
            args = str(step.get("arguments") or "").strip()
            if args:
                label = f"{label}: {args}"
            lines.append(label)
            err = str(step.get("error") or "").strip()
            if err:
                lines.append(f"  error: {err}")
    else:
        lines.append("No tool steps are stored.")
    lines.extend(
        [
            "",
            "This export does not change the service.",
            "The model transcript is not stored and is not included.",
            "",
        ]
    )
    return "\n".join(lines)
