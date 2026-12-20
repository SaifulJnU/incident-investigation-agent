"""The investigation agent. It searches, reads the lines, and writes the note.

The tools are read-only. The model chooses the query and can search again.
A run stops at the connector-call cap. The worker stores each tool result.
"""

from __future__ import annotations

from datetime import datetime

from strands import Agent, tool
from strands.types.exceptions import StructuredOutputException

from incident_investigation_agent.core.config import Settings, enabled_connectors
from incident_investigation_agent.domain.dependencies import dependency_lines
from incident_investigation_agent.domain.evidence import EVIDENCE_KINDS, EvidenceStore
from incident_investigation_agent.infrastructure.connectors.catalog import Search, ordered
from incident_investigation_agent.core.tracing import model_span, set_tool_status, tool_span
from incident_investigation_agent.services.cost import remember_usage, usage_from_metrics
from incident_investigation_agent.infrastructure.llm import build_model
from incident_investigation_agent.infrastructure.redact import configured_secrets, redact
from incident_investigation_agent.services.gather import FINDING_TEXT_LIMIT, LINE_CAP
from incident_investigation_agent.services.report import InvestigationReport, note_from_result
from incident_investigation_agent.services.retry import call_with_retry
from incident_investigation_agent.services.steps import argument_key, current_steps
from incident_investigation_agent.services.timeline import events_from, gap_sentence

NUDGE = (
    "You have not looked at a source yet. Call them in order: latency and the error rate, "
    "then every log source, then commits and Kubernetes events, then the pull request, then the diff. A later step "
    "is refused until the earlier one has been called. Do not invent an error rate a tool did "
    "not return. Read another service on this case when one is named. Then write the note."
)
_STAGE_RANK = {"metric": 0, "log": 1, "trace": 2, "deploy": 3, "pr": 4, "diff": 5}
_BEFORE = {
    "metric": (),
    "log": ("metric",),
    "trace": ("metric", "log"),
    "deploy": ("metric", "log"),
    "pr": ("metric", "log", "deploy"),
    "diff": ("metric", "log", "deploy"),
}
_ORDER_TEXT = {
    "metric": "Read latency and the error rate first.",
    "log": "Read the logs after the metric and before commits.",
    "deploy": "List commits and Kubernetes events after the logs and before the pull request and the diff.",
    "pr": "Read the pull request after the commits.",
    "diff": "Read the diff after the commits.",
}
_LIMIT = "This run reached its search limit. Write the note from the lines you already have."
_KIND = {
    "log": "logs. Search this source on its own. An empty result here does not mean another log source is empty.",
    "change": "recent changes, such as commits. This is not a log search.",
    "symptom": "a metric or symptom. This is not a log search.",
    "timeline": "a timeline fact. This is not a log search.",
    "hypothesis": "a recorded hypothesis. This is not a log search.",
}

_PROMPT = """You are the investigation agent. You decide what to look at, read the results, and then write the note.

Services you may read: {services}.
Do not read any other service.

Sources you can call:
{sources}

These sources are different questions. Use each listed source before you decide the cause.
Call them in this order when they are listed: latency and the error rate, then every log source, then commits and Kubernetes events, then the pull request, then the diff.
A tool refuses a later step until those earlier steps have been called. Skip a step that is not listed.
If a metric tool says the rate was not queried, leave it unstated. Do not invent one.
A trace waits until the logs have been read.
Read logs from every log source. One source being empty does not settle the others.
When a change source is listed, read recent changes before you name a cause.
When a metric source is listed, read latency and the error rate before you describe the impact.
When a trace source is listed, pass a trace id or a log line that contains one. The result names the span that line joins.
When another service is on this case, read that service too. Its logs or its deploy can explain this one.
Configured dependencies (company settings, not inferred from names):
{dependencies}
A dependency is searchable only when it is named on this case. Do not invent a dependency that is not listed.
After a line names a version, a status code, a host, or a sharper error, look that up if you have not already.
Stop when each listed source has been used for the question in the brief, or when a tool says this run reached its search limit.
You can only read. You cannot restart, roll back, deploy, commit, or push.

A tool result ends with an evidence id. Put that id on the leading cause, and on the alternative when that result supports the sentence.
Cite only an evidence id a tool returned. A cause with no evidence id has to say the evidence is missing.
Your last step returns the investigation report. The leading cause needs an evidence id. A report without one is rejected, and the labeled lines are stored instead. An empty note fails the run.
When a commit sha is listed, read that commit's pull request and its diff, and pass the sha as the query.
You can only read a pull request. You cannot open, merge, or change one.
When a computed gap sentence is given, quote that sentence. Do not write a different gap.
Do not say the cause is confirmed.

When you write the note, use at most eight short lines, in this order: Impact, Leading cause, Alternative, Confidence, Next checks, Safest mitigation.
One sentence each. Do not use headings or bullet lists. Do not write a tool call in the note.
Compare the sources. If they disagree, say which source said what.
A tool result in this conversation means that source was checked. Say what that result contained. Say a source was not checked only when you never called its tool.
If a fact is not in the brief or a tool result, say it is unknown.
Quote the words you searched. Do not invent a query, a metric, a stack trace, or customer impact.
Do not say this run restarted, rolled back, deployed, committed, or pushed.
"""


class SearchBudget:
    """How many connector calls this run may still make."""

    def __init__(self, limit: int) -> None:
        self.limit = limit
        self.used = 0
        self.stopped = False

    def allow(self) -> bool:
        if self.used >= self.limit:
            self.stopped = True
            return False
        self.used += 1
        return True


def agent_prompt(
    services: tuple[str, ...],
    sources: tuple[str, ...] = (),
    dependencies: tuple[str, ...] = (),
) -> str:
    listed = ", ".join(services) if services else "none"
    available = "\n".join(sources) if sources else "- none"
    mapped = "\n".join(dependencies) if dependencies else "- none configured"
    return _PROMPT.format(services=listed, sources=available, dependencies=mapped)


def source_lines(settings: Settings) -> tuple[str, ...]:
    """What the agent can call, one line per source, so a log is not treated as a deploy."""
    lines: list[str] = []
    seen: set[str] = set()
    for connector, search in _in_order(settings):
        if search.label in seen:
            continue
        seen.add(search.label)
        if search.label in {
            "query_local_latency",
            "query_datadog_metric",
        }:
            lines.append(
                f"- {search.label}: {connector.title}, latency. "
                "This is not a log search. Read it before the logs."
            )
            continue
        if search.label in {
            "query_local_error_rate",
            "query_datadog_error_rate",
        }:
            lines.append(
                f"- {search.label}: {connector.title}, error rate. "
                "This is not a log search. If it was not queried, do not invent a rate."
            )
            continue
        if search.label == "read_pull_request":
            lines.append(
                f"- {search.label}: {connector.title}, the pull request for one commit. "
                "Pass the commit sha. Read-only. This is not a log search."
            )
            continue
        if search.label == "read_trace":
            lines.append(
                f"- {search.label}: {connector.title}, one trace. "
                "Pass a trace id or a log line that contains one. This is not a log search."
            )
            continue
        if search.label == "read_kubernetes_events":
            lines.append(
                f"- {search.label}: {connector.title}, events and pod status. "
                "Read-only. This does not restart or scale the service."
            )
            continue
        kind = _KIND.get(search.kind, "a read-only fact.")
        lines.append(f"- {search.label}: {connector.title}, {kind}")
    return tuple(lines)


def allowed_services(service: str | None, related: tuple[str, ...] = ()) -> tuple[str, ...]:
    names: list[str] = []
    if service and service.strip():
        names.append(service.strip())
    for item in related:
        name = item.strip()
        if name and name not in names:
            names.append(name)
    return tuple(names)


def search_tools(
    settings: Settings,
    store: EvidenceStore,
    services: tuple[str, ...],
    started_at: datetime | None,
    budget: SearchBudget,
):
    """One read-only tool per enabled search. The model picks the service and the query."""
    tools = []
    seen: set[str] = set()
    many = len(services) > 1
    for connector, search in _in_order(settings):
        if search.label in seen:
            continue
        seen.add(search.label)
        tools.append(
            _search_tool(search, connector.title, settings, services, started_at, store, budget, many)
        )
    return tools


_REPORT_PROMPT = (
    "Format the note as the investigation report. "
    "The leading cause needs an evidence id a tool returned."
)


def _ask(agent: Agent, prompt: str, provider: str = "") -> str:
    """One turn. The last step is the report object. Rejected text is kept as the note."""
    with model_span(provider):
        try:
            result = agent(
                prompt,
                structured_output_model=InvestigationReport,
                structured_output_prompt=_REPORT_PROMPT,
            )
        except StructuredOutputException:
            text = _last_assistant_text(agent)
            if not text.strip():
                raise RuntimeError("The model returned an empty note.") from None
            return text
        return note_from_result(result)


def _last_assistant_text(agent: Agent) -> str:
    messages = getattr(agent, "messages", None) or []
    for message in reversed(messages):
        if not isinstance(message, dict) or message.get("role") != "assistant":
            continue
        content = message.get("content") or []
        parts = [
            str(block.get("text", "")).strip()
            for block in content
            if isinstance(block, dict) and str(block.get("text", "")).strip()
        ]
        if parts:
            return "\n".join(parts)
    return ""


def investigate_case(
    settings: Settings,
    store: EvidenceStore,
    prompt: str,
    service: str | None,
    related: tuple[str, ...] = (),
    started_at: datetime | None = None,
) -> str:
    """Let the model search, then return its note. The caller stores that note."""
    services = allowed_services(service, related)
    budget = SearchBudget(settings.max_connector_calls)
    tools = search_tools(settings, store, services, started_at, budget)
    agent = None
    try:
        agent = Agent(
            model=build_model(settings, max_tokens=800),
            tools=tools,
            system_prompt=agent_prompt(
                services,
                source_lines(settings),
                dependency_lines(settings.service_dependencies, services),
            ),
            callback_handler=None,
            load_tools_from_directory=False,
        )
        result = _ask(agent, prompt, settings.model_provider)
        if tools and budget.used == 0:
            result = _ask(agent, NUDGE, settings.model_provider)
        gap = uncovered(store, services, settings)
        if gap and budget.used < budget.limit:
            result = _ask(agent, gap, settings.model_provider)
        sentence = gap_sentence(events_from(store.list()))
        if sentence:
            result = _ask(
                agent,
                "The gap below is computed from the evidence timestamps. "
                f"Quote it if you mention a gap: {sentence} "
                "Do not state a different gap. Revise the note.",
                settings.model_provider,
            )
        return result
    finally:
        remember_usage(usage_from_metrics(getattr(agent, "event_loop_metrics", None)))


def _stage(search: Search) -> str:
    """Where this call sits. The metric is first and the diff is last."""
    if search.label == "read_commit_diff":
        return "diff"
    if search.label == "read_pull_request":
        return "pr"
    if search.label in {"list_recent_commits", "read_kubernetes_events"}:
        return "deploy"
    if search.label == "read_trace":
        return "trace"
    if search.kind == "symptom":
        return "metric"
    return "log"


def _in_order(settings: Settings):
    """Enabled searches, metric then logs then a trace then commits then the pull then the diff."""
    rows = []
    for connector in ordered(enabled_connectors(settings.app_env, settings.connectors)):
        for search in connector.searches:
            rows.append((_STAGE_RANK[_stage(search)], connector.name, search.label, connector, search))
    rows.sort(key=lambda item: item[:3])
    return tuple((connector, search) for _rank, _name, _label, connector, search in rows)


def _order_block(search: Search, settings: Settings, used: set[str]) -> str | None:
    """The sentence that stops a later step. Empty when this step is next."""
    stage = _stage(search)
    labels: dict[str, list[str]] = {}
    seen: set[str] = set()
    for _connector, item in _in_order(settings):
        if item.label in seen:
            continue
        seen.add(item.label)
        labels.setdefault(_stage(item), []).append(item.label)
    for earlier in _BEFORE[stage]:
        missing = [label for label in labels.get(earlier, ()) if label not in used]
        if missing:
            return f"{_ORDER_TEXT[earlier]} Call {_join_calls(missing)} first."
    return None


def _join_calls(labels: list[str]) -> str:
    if len(labels) == 1:
        return labels[0]
    if len(labels) == 2:
        return f"{labels[0]} and {labels[1]}"
    return ", ".join(labels[:-1]) + f", and {labels[-1]}"


def uncovered(store: EvidenceStore, services: tuple[str, ...], settings: Settings) -> str | None:
    """Sources and services the agent has not read yet. One reminder, then the note stands."""
    used = {item.source for item in store.list()}
    missed: list[str] = []
    seen: set[str] = set()
    for connector, search in _in_order(settings):
        if search.label in seen or search.label in used:
            continue
        seen.add(search.label)
        missed.append(f"{search.label} ({connector.title})")
    text = " ".join(item.summary for item in store.list())
    unread = [name for name in services if name not in text]
    if not missed and not unread:
        return None
    parts: list[str] = []
    if missed:
        parts.append("You have not called " + ", ".join(missed) + ".")
        parts.append(
            "Call latency and the error rate, then the logs, then commits and Kubernetes events, then the pull request, then the diff."
        )
    if unread:
        parts.append("You have not read " + ", ".join(unread) + ".")
    parts.append("Look at those, then revise the note.")
    return " ".join(parts)


def _search_tool(
    search: Search,
    title: str,
    settings: Settings,
    services: tuple[str, ...],
    started_at: datetime | None,
    store: EvidenceStore,
    budget: SearchBudget,
    many: bool,
):
    def run(service: str, query: str) -> str:
        return _call(search, title, settings, services, started_at, store, budget, many, service, query)

    def once(service: str) -> str:
        return _call(search, title, settings, services, started_at, store, budget, many, service, "")

    chosen = run if search.repeats else once
    chosen.__name__ = search.label
    kind = _KIND.get(search.kind, "a read-only fact.")
    chosen.__doc__ = (
        f"Read {title}. {kind} Does not change the service.\n\n"
        "Args:\n"
        "    service: The owning service, or a related service named on this case.\n"
    )
    if search.repeats:
        if search.label in {"read_commit_diff", "read_pull_request"}:
            chosen.__doc__ += "    query: The commit sha. Read-only.\n"
        elif search.label == "read_trace":
            chosen.__doc__ += "    query: A trace id, or a log line that contains trace=<id>.\n"
        else:
            chosen.__doc__ += "    query: A short word, status code, or version.\n"
    return tool(chosen)


def _call(
    search: Search,
    title: str,
    settings: Settings,
    services: tuple[str, ...],
    started_at: datetime | None,
    store: EvidenceStore,
    budget: SearchBudget,
    many: bool,
    service: str,
    query: str,
) -> str:
    with tool_span(search.label) as span:
        name = service.strip()
        if name not in services:
            set_tool_status(span, "refused")
            listed = ", ".join(services) if services else "none"
            return f"You cannot search {name or 'that service'} on this case. You can search: {listed}."
        book = current_steps()
        key = argument_key(name, query)
        if book is not None:
            replay = book.replay(search.label, key)
            if replay is not None:
                set_tool_status(span, "replayed")
                return replay
        blocked = _order_block(search, settings, {item.source for item in store.list()})
        if blocked:
            set_tool_status(span, "refused")
            return blocked
        if not budget.allow():
            set_tool_status(span, "limited")
            if budget.stopped and not _already_limited(store):
                store.add("timeline", _LIMIT, "worker")
            return _LIMIT
        failed: Exception | None = None
        try:
            text = call_with_retry(
                lambda: search.call(settings, name, query, LINE_CAP, started_at)
            )
        except Exception as exc:
            failed = exc
            text = f"{search.failure}: {exc.__class__.__name__}."
        set_tool_status(span, "failed" if failed else "completed")
        cleaned = redact(str(text), configured_secrets(settings)).strip()
        if not cleaned:
            cleaned = f"{search.failure}: the search returned nothing."
        summary = cleaned if len(cleaned) <= FINDING_TEXT_LIMIT else cleaned[: FINDING_TEXT_LIMIT - 3] + "..."
        shown = f"{title} {name}: {summary}" if many else f"{title}: {summary}"
        kind = search.kind if search.kind in EVIDENCE_KINDS else "log"
        item = store.add(kind, shown, search.label)
        if book is not None:
            book.record(
                search.label,
                key,
                status="failed" if failed else "completed",
                error="" if failed is None else f"{search.failure}: {failed.__class__.__name__}.",
                evidence_id=item.id,
            )
        if item.id:
            return f"{shown}\nEvidence id: {item.id}"
        return shown


def _already_limited(store: EvidenceStore) -> bool:
    return any(item.summary == _LIMIT for item in store.list())
