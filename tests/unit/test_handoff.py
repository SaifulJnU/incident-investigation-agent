"""JetStream is the handoff. The run row stays the record."""

import uuid
from dataclasses import replace

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from incident_investigation_agent.api.app import create_app
from incident_investigation_agent.db.models import (
    Approval,
    Base,
    InvestigationRun,
    OutboxMessage,
    ToolStep,
    utcnow,
)
from incident_investigation_agent.domain.evidence import Evidence
from incident_investigation_agent.infrastructure.connectors.catalog import Search
from incident_investigation_agent.repositories.cases import (
    add_evidence,
    enqueue_outbox,
    open_incident,
    queue_run,
    save_hypotheses,
    save_timeline,
)
from incident_investigation_agent.services.agent import SearchBudget, _call
from incident_investigation_agent.services.approval import record_approval
from incident_investigation_agent.services.handoff import decide, deliver, publish_pending
from incident_investigation_agent.services.heartbeat import record_beat
from incident_investigation_agent.services.hypothesis import HypothesisDraft
from incident_investigation_agent.services.investigation import execute
from incident_investigation_agent.services.retry import call_with_retry
from incident_investigation_agent.services.steps import StepBook, argument_key, reset_steps, use_steps
from incident_investigation_agent.services.timeline import ClockEvent
from tests.integration.test_api import _auth, _open_case, _settings


class _Message:
    def __init__(self, run_id):
        self.run_id = str(run_id)
        self.actions: list = []

    def ack(self):
        self.actions.append("ack")

    def nak(self, delay: float = 0):
        self.actions.append(("nak", delay))

    def working(self):
        self.actions.append("working")


class _Handoff:
    def __init__(self):
        self.published: list[str] = []

    def publish(self, run_id: str) -> None:
        self.published.append(run_id)


def _factory():
    engine = create_engine(
        "sqlite+pysqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False)


def _queued(factory):
    with factory() as session:
        incident = open_incident(
            session,
            title="Checkout errors",
            summary="500s after the deploy.",
            service="checkout-api",
            severity="sev2",
            started_at=utcnow(),
            opened_by="oncall",
            opened_by_name="On-call engineer",
        )
        run = queue_run(
            session,
            incident,
            provider="ollama",
            model_name="llama3.1",
            requested_by="oncall",
            requested_by_name="On-call engineer",
        )
        session.commit()
        return incident.id, run.id


def _settings_local():
    return _settings()


def test_a_queued_delivery_starts_once_and_acks_when_the_run_finishes():
    factory = _factory()
    _incident_id, run_id = _queued(factory)
    message = _Message(run_id)
    calls = []

    def finish(delivered):
        calls.append(delivered)
        with factory() as session:
            run = session.get(InvestigationRun, delivered)
            run.status = "completed"
            session.commit()

    outcome = deliver(factory, _settings_local(), "worker-a", message, finish)
    assert outcome == "start"
    assert calls == [run_id]
    assert "working" in message.actions
    assert message.actions[-1] == "ack"


def test_a_live_run_is_not_started_again():
    factory = _factory()
    _incident_id, run_id = _queued(factory)
    with factory() as session:
        run = session.get(InvestigationRun, run_id)
        run.status = "running"
        run.worker_name = "worker-a"
        record_beat(session, name="worker-a")
        session.commit()
    message = _Message(run_id)
    outcome = deliver(factory, _settings_local(), "worker-b", message, lambda _run: (_ for _ in ()).throw(AssertionError("started")))
    assert outcome == "skip"
    assert message.actions == [("nak", 5)]


def test_a_dead_worker_is_resumed_and_a_failed_run_stays_failed():
    factory = _factory()
    _incident_id, run_id = _queued(factory)
    with factory() as session:
        run = session.get(InvestigationRun, run_id)
        run.status = "running"
        run.worker_name = "gone"
        session.commit()
    resumed = _Message(run_id)
    calls = []
    deliver(
        factory,
        _settings_local(),
        "worker-b",
        resumed,
        lambda delivered: calls.append(delivered),
    )
    assert calls == [run_id]
    with factory() as session:
        run = session.get(InvestigationRun, run_id)
        assert run.status == "running"
        assert run.worker_name == "worker-b"
        run.status = "failed"
        session.commit()
    again = _Message(run_id)
    outcome = deliver(
        factory,
        _settings_local(),
        "worker-c",
        again,
        lambda _run: (_ for _ in ()).throw(AssertionError("started")),
    )
    assert outcome == "done"
    assert again.actions == ["ack"]


def test_an_unpublished_row_is_sent_once_with_the_run_id():
    factory = _factory()
    _incident_id, run_id = _queued(factory)
    with factory() as session:
        enqueue_outbox(session, run_id)
        session.commit()
    handoff = _Handoff()
    assert publish_pending(factory, handoff) == 1
    assert handoff.published == [str(run_id)]
    assert publish_pending(factory, handoff) == 0
    with factory() as session:
        row = session.scalar(select(OutboxMessage).where(OutboxMessage.run_id == run_id))
        assert row.published_at is not None


def test_a_finished_cloudwatch_query_is_not_repeated():
    factory = _factory()
    incident_id, run_id = _queued(factory)
    with factory() as session:
        item = add_evidence(
            session,
            incident_id,
            kind="log",
            summary="CloudWatch: vault timeout",
            source="search_cloudwatch",
        )
        session.commit()
        evidence_id = str(item.id)
    book = StepBook(factory, incident_id, run_id)
    key = argument_key("checkout-api", "timeout")
    book.record("search_cloudwatch", key, status="completed", evidence_id=evidence_id)
    called = []

    def fail_if_called(*_args, **_kwargs):
        called.append(1)
        raise AssertionError("repeated")

    search = Search("search_cloudwatch", "log", "CloudWatch search failed", fail_if_called)
    token = use_steps(book)
    try:
        text = _call(
            search,
            "CloudWatch",
            _settings_local(),
            ("checkout-api",),
            None,
            _Store(),
            SearchBudget(4),
            False,
            "checkout-api",
            "timeout",
        )
    finally:
        reset_steps(token)
    assert called == []
    assert "vault timeout" in text
    assert evidence_id in text


def test_a_connector_failure_is_retried_then_recorded():
    waits: list[float] = []
    attempts = {"n": 0}

    def flaky():
        attempts["n"] += 1
        raise TimeoutError("slow")

    try:
        call_with_retry(flaky, attempts=3, pause=waits.append)
    except TimeoutError:
        pass
    assert attempts["n"] == 3
    assert len(waits) == 2
    assert waits[1] > waits[0]

    factory = _factory()
    incident_id, run_id = _queued(factory)
    book = StepBook(factory, incident_id, run_id)
    search = Search(
        "search_cloudwatch",
        "log",
        "CloudWatch search failed",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(TimeoutError("slow")),
    )
    token = use_steps(book)
    try:
        import incident_investigation_agent.services.retry as retry

        original = retry.time.sleep
        retry.time.sleep = waits.append
        try:
            text = _call(
                search,
                "CloudWatch",
                _settings_local(),
                ("checkout-api",),
                None,
                _Store(),
                SearchBudget(4),
                False,
                "checkout-api",
                "timeout",
            )
        finally:
            retry.time.sleep = original
    finally:
        reset_steps(token)
    assert "CloudWatch search failed: TimeoutError." in text
    with factory() as session:
        step = session.scalars(select(ToolStep)).one()
    assert step.status == "failed"
    assert step.name == "search_cloudwatch"


def test_a_rollback_suggestion_stays_waiting_and_cannot_be_executed():
    factory = _factory()
    incident_id, run_id = _queued(factory)

    def investigate(_settings, _store, _prompt, _service, _related=()):
        return "Safest mitigation: roll back the pool change."

    execute(factory, _settings_local(), run_id, investigate)
    with factory() as session:
        row = session.scalars(select(Approval)).one()
        assert row.status == "waiting"
        assert row.action == "rollback"
        assert row.target == "checkout-api"
        approval_id = row.id
    app = create_app(factory, settings=_settings_local())
    with TestClient(app) as client:
        headers = _auth(client, "oncall", "oncall-password")
        refused = client.post(
            f"/api/incidents/{incident_id}/approvals/{approval_id}/execute",
            headers=headers,
        )
        assert refused.status_code == 409
        assert "does not execute a rollback" in refused.json()["detail"]
    with factory() as session:
        row = session.get(Approval, approval_id)
        assert row.status == "waiting"


def test_a_note_without_a_rollback_stores_no_approval():
    factory = _factory()
    incident_id, run_id = _queued(factory)
    record_approval(factory, incident_id, run_id, "Leading cause: vault timeout.", "checkout-api")
    with factory() as session:
        assert session.scalars(select(Approval)).all() == []


def test_markdown_exports_the_hypothesis_and_the_timeline():
    factory = _factory()
    incident_id, run_id = _queued(factory)
    with factory() as session:
        item = add_evidence(
            session,
            incident_id,
            kind="log",
            summary="card vault timeout",
            source="search_cloudwatch",
        )
        save_hypotheses(
            session,
            incident_id,
            run_id,
            [
                HypothesisDraft(
                    role="leading",
                    text="The pool change lined up with the vault timeout.",
                    confidence="high",
                    evidence_ids=(str(item.id),),
                )
            ],
        )
        save_timeline(
            session,
            incident_id,
            run_id,
            [
                ClockEvent(
                    observed_at=utcnow(),
                    kind="error",
                    summary="card vault timeout",
                    evidence_id=str(item.id),
                )
            ],
            "commit abc1234 at 14:02:00 UTC, first database timeout at 14:02:40 UTC.",
        )
        session.commit()
    app = create_app(factory, settings=_settings_local())
    with TestClient(app) as client:
        headers = _auth(client, "oncall", "oncall-password")
        exported = client.get(f"/api/incidents/{incident_id}/report.md", headers=headers)
    assert exported.status_code == 200
    assert exported.headers["content-type"].startswith("text/markdown")
    body = exported.text
    assert "The pool change lined up with the vault timeout." in body
    assert "commit abc1234 at 14:02:00 UTC, first database timeout at 14:02:40 UTC." in body
    assert "card vault timeout" in body
    assert "does not change the service" in body


def test_nats_publishes_the_run_and_a_full_queue_publishes_nothing_more():
    engine = create_engine(
        "sqlite+pysqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    app = create_app(factory, settings=replace(_settings(), nats_url="nats://127.0.0.1:4222", max_queued_runs=1))
    handoff = _Handoff()
    app.state.handoff = handoff
    with TestClient(app) as client:
        headers = _auth(client, "oncall", "oncall-password")
        first = _open_case(client, headers, "Checkout errors")
        queued = client.post(f"/api/incidents/{first}/investigate", headers=headers)
        assert queued.status_code == 202
        run_id = queued.json()["id"]
        again = client.post(f"/api/incidents/{first}/investigate", headers=headers)
        assert again.status_code == 409
        second = _open_case(client, headers, "Checkout latency")
        refused = client.post(f"/api/incidents/{second}/investigate", headers=headers)
        assert refused.status_code == 429
    assert handoff.published == [run_id]
    with factory() as session:
        rows = session.scalars(select(OutboxMessage)).all()
    assert len(rows) == 1
    assert str(rows[0].run_id) == run_id
    assert rows[0].published_at is not None


def test_an_empty_nats_url_keeps_notify_and_writes_no_outbox():
    factory = _factory()
    app = create_app(factory, settings=_settings())
    with TestClient(app) as client:
        headers = _auth(client, "oncall", "oncall-password")
        incident_id = _open_case(client, headers, "Checkout errors")
        queued = client.post(f"/api/incidents/{incident_id}/investigate", headers=headers)
        assert queued.status_code == 202
    with factory() as session:
        assert session.scalars(select(OutboxMessage)).all() == []


class _Store:
    def add(self, kind: str, summary: str, source: str) -> Evidence:
        return Evidence(kind=kind, summary=summary, source=source, recorded_at="", id=str(uuid.uuid4()))

    def list(self):
        return []


def test_argument_key_ignores_surrounding_spaces():
    assert argument_key(" checkout-api ", " timeout ") == argument_key("checkout-api", "timeout")
