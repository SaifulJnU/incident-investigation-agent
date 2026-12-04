"""Markdown for one case, built from the hypothesis rows and the timeline."""

from __future__ import annotations


def render_markdown(detail: dict) -> str:
    """The note a person can copy. It does not include a way to change the service."""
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
    lines.extend(["", "This export does not change the service.", ""])
    return "\n".join(lines)
