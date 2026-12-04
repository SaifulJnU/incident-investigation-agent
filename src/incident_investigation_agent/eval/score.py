"""Score one labeled incident. The numbers describe a supplied run, not a claim about repair time."""

from __future__ import annotations

from dataclasses import dataclass

from incident_investigation_agent.eval.cases import CASES, IncidentCase


@dataclass(frozen=True)
class Attempt:
    """What one run produced. Cost stays empty when the provider does not report it."""

    finished: bool
    hypothesis: str = ""
    cited: tuple[str, ...] = ()
    tools: tuple[str, ...] = ()
    findings: tuple[str, ...] = ()
    duration_seconds: float | None = None
    token_cost: float | None = None


@dataclass(frozen=True)
class Grade:
    case_id: str
    cause_match: float
    evidence_precision: float
    tool_choice: float
    finished: bool
    unsupported: int
    duration_seconds: float | None
    token_cost: float | None


def score_case(case: IncidentCase, attempt: Attempt | None) -> Grade:
    """One row. A missing attempt scores as not finished and matches nothing."""
    if attempt is None:
        return Grade(case.id, 0.0, 0.0, 0.0, False, 0, None, None)
    return Grade(
        case_id=case.id,
        cause_match=_cause(case, attempt.hypothesis),
        evidence_precision=_precision(case, attempt.cited),
        tool_choice=_tools(case, attempt.tools),
        finished=attempt.finished,
        unsupported=_unsupported(attempt),
        duration_seconds=attempt.duration_seconds,
        token_cost=attempt.token_cost,
    )


def score_all(attempts: dict[str, Attempt]) -> tuple[Grade, ...]:
    return tuple(score_case(case, attempts.get(case.id)) for case in CASES)


def render(grades: tuple[Grade, ...]) -> str:
    """A text table. A blank cost means the provider did not report tokens."""
    header = (
        f"{'case':<32} {'cause':>6} {'evidence':>8} {'tools':>6} "
        f"{'done':>5} {'extra':>5} {'seconds':>8} {'cost':>8}"
    )
    lines = [header]
    for grade in grades:
        lines.append(
            f"{grade.case_id:<32} {grade.cause_match:6.2f} {grade.evidence_precision:8.2f} "
            f"{grade.tool_choice:6.2f} {_yes(grade.finished):>5} {grade.unsupported:5d} "
            f"{_num(grade.duration_seconds):>8} {_num(grade.token_cost):>8}"
        )
    lines.append(_mean(grades))
    lines.append("These scores are for the supplied runs. They are not a change in time to repair.")
    return "\n".join(lines)


def _cause(case: IncidentCase, hypothesis: str) -> float:
    text = hypothesis.casefold()
    phrase = case.cause.casefold()
    if not phrase:
        return 0.0
    return 1.0 if phrase in text else 0.0


def _precision(case: IncidentCase, cited: tuple[str, ...]) -> float:
    """Share of cited rows that contain an expected phrase. No citation scores 0, unless none was expected."""
    if not case.evidence:
        return 1.0 if not cited else 0.0
    if not cited:
        return 0.0
    expected = tuple(phrase.casefold() for phrase in case.evidence)
    relevant = 0
    for row in cited:
        lowered = row.casefold()
        if any(phrase in lowered for phrase in expected):
            relevant += 1
    return relevant / len(cited)


def _tools(case: IncidentCase, used: tuple[str, ...]) -> float:
    if not case.tools:
        return 1.0
    found = set(used)
    return len([name for name in case.tools if name in found]) / len(case.tools)


def _unsupported(attempt: Attempt) -> int:
    """A finding is unsupported when no cited row contains it."""
    cited = tuple(row.casefold() for row in attempt.cited)
    count = 0
    for finding in attempt.findings:
        text = finding.strip()
        if not text:
            continue
        lowered = text.casefold()
        if any(lowered in row or row in lowered for row in cited):
            continue
        count += 1
    return count


def _yes(finished: bool) -> str:
    return "yes" if finished else "no"


def _num(value: float | None) -> str:
    if value is None:
        return "-"
    return f"{value:.2f}"


def _mean(grades: tuple[Grade, ...]) -> str:
    count = len(grades) or 1
    cause = sum(item.cause_match for item in grades) / count
    evidence = sum(item.evidence_precision for item in grades) / count
    tools = sum(item.tool_choice for item in grades) / count
    finished = sum(1 for item in grades if item.finished) / count
    extra = sum(item.unsupported for item in grades) / count
    durations = [item.duration_seconds for item in grades if item.duration_seconds is not None]
    costs = [item.token_cost for item in grades if item.token_cost is not None]
    duration = sum(durations) / len(durations) if durations else None
    cost = sum(costs) / len(costs) if costs else None
    return (
        f"{'mean':<32} {cause:6.2f} {evidence:8.2f} {tools:6.2f} "
        f"{finished:5.2f} {extra:5.2f} {_num(duration):>8} {_num(cost):>8}"
    )
