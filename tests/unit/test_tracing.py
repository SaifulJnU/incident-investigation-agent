import threading

import pytest
from opentelemetry.trace import StatusCode

from incident_investigation_agent.core.config import Settings
from incident_investigation_agent.core.tracing import (
    configure_tracing,
    investigation_span,
    memory_spans,
    model_span,
)
from incident_investigation_agent.domain.evidence import Evidence
from incident_investigation_agent.infrastructure.connectors.catalog import Search
from incident_investigation_agent.services.agent import SearchBudget, _call
from incident_investigation_agent.services.steps import reset_steps, use_steps

_CASE = "11111111-1111-1111-1111-111111111111"
_RUN = "22222222-2222-2222-2222-222222222222"
_SECRET = "super-secret-token"


class _Store:
    def __init__(self) -> None:
        self.rows: list[Evidence] = []

    def add(self, kind: str, summary: str, source: str) -> Evidence:
        item = Evidence(kind, summary, source, "2026-09-22T14:02:40+00:00", id="evidence-1")
        self.rows.append(item)
        return item

    def list(self) -> list[Evidence]:
        return list(self.rows)


class _Book:
    def __init__(self, replay: str | None = None) -> None:
        self.replayed = replay
        self.recorded = False

    def replay(self, name: str, arguments: str) -> str | None:
        return self.replayed

    def record(self, *args, **kwargs) -> None:
        self.recorded = True


def _settings() -> Settings:
    return Settings(
        model_provider="ollama",
        ollama_host="http://localhost:11434",
        ollama_model="llama3.1",
        bedrock_model_id="test-model",
        aws_region="us-west-2",
        log_dir=__import__("pathlib").Path("examples/logs"),
        case_dir=__import__("pathlib").Path("examples/cases"),
        database_url="sqlite://",
    )


def _search(call) -> Search:
    return Search(label="search_logs", kind="log", failure="Logs were not checked", call=call)


def _text(span) -> str:
    values = [span.name, span.status.description or ""]
    values.extend(str(value) for value in (span.attributes or {}).values())
    for event in span.events:
        values.append(event.name)
        values.extend(str(value) for value in event.attributes.values())
    return " ".join(values)


def test_a_collector_url_must_be_http():
    with pytest.raises(ValueError, match="http://"):
        configure_tracing("ftp://collector")


def test_an_investigation_span_names_the_run_and_not_the_note():
    finished = memory_spans()
    note = "card vault timeout at 02:15"
    with investigation_span(_CASE, _RUN, "checkout-api"):
        with model_span("ollama"):
            pass
        with model_span(note):
            pass

    spans = finished.get_finished_spans()
    named = {span.name: span for span in spans}
    investigation = named["investigation"]
    assert investigation.attributes["case.id"] == _CASE
    assert investigation.attributes["run.id"] == _RUN
    assert investigation.attributes["incident.service"] == "checkout-api"
    assert note not in _text(investigation)
    providers = [
        span.attributes.get("model.provider")
        for span in spans
        if span.name == "model"
    ]
    assert providers == ["ollama", None]


def test_a_tool_span_names_the_tool_and_not_the_query():
    finished = memory_spans()
    called = []

    def call(settings, service, query, limit, started_at):
        called.append(query)
        return f"line {query}"

    with investigation_span(_CASE, _RUN, "checkout-api"):
        text = _call(
            _search(call),
            "Local logs",
            _settings(),
            ("checkout-api",),
            None,
            _Store(),
            SearchBudget(4),
            False,
            "checkout-api",
            _SECRET,
        )

    assert _SECRET in text
    spans = {span.name: span for span in finished.get_finished_spans()}
    tool = spans["tool"]
    assert tool.attributes["tool.name"] == "search_logs"
    assert tool.attributes["tool.status"] == "completed"
    assert tool.parent.span_id == spans["investigation"].context.span_id
    assert _SECRET not in _text(tool)
    assert called == [_SECRET]


def test_a_failed_tool_does_not_put_the_error_on_the_span():
    finished = memory_spans()

    def call(settings, service, query, limit, started_at):
        raise RuntimeError(f"token {_SECRET}")

    _call(
        _search(call),
        "Local logs",
        _settings(),
        ("checkout-api",),
        None,
        _Store(),
        SearchBudget(4),
        False,
        "checkout-api",
        "timeout",
    )
    tool = finished.get_finished_spans()[-1]
    assert tool.attributes["tool.status"] == "failed"
    assert tool.status.status_code == StatusCode.ERROR
    assert not tool.status.description
    assert _SECRET not in _text(tool)
    assert tool.events == ()


def test_a_refused_replay_or_limit_is_named():
    finished = memory_spans()
    store = _Store()
    settings = _settings()
    search = _search(lambda *args: "line")

    _call(search, "Local logs", settings, ("checkout-api",), None, store, SearchBudget(4), False, "payments-api", "timeout")
    book = _Book("already finished")
    token = use_steps(book)
    try:
        _call(search, "Local logs", settings, ("checkout-api",), None, store, SearchBudget(4), False, "checkout-api", "timeout")
    finally:
        reset_steps(token)
    _call(search, "Local logs", settings, ("checkout-api",), None, store, SearchBudget(0), False, "checkout-api", "timeout")

    statuses = [span.attributes["tool.status"] for span in finished.get_finished_spans()]
    assert statuses == ["refused", "replayed", "limited"]
    assert book.recorded is False
    assert _SECRET not in " ".join(_text(span) for span in finished.get_finished_spans())


def test_two_runs_do_not_share_a_span():
    finished = memory_spans()
    barrier = threading.Barrier(2)
    runs = (
        "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
        "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb",
    )

    def work(run_id: str) -> None:
        with investigation_span(_CASE, run_id, "checkout-api"):
            barrier.wait(timeout=2)

    threads = [threading.Thread(target=work, args=(run_id,)) for run_id in runs]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=2)
        assert thread.is_alive() is False

    found = {
        span.attributes["run.id"]
        for span in finished.get_finished_spans()
        if span.name == "investigation"
    }
    assert found == set(runs)
