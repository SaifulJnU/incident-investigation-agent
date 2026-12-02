from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from incident_investigation_agent.core.config import Settings
from incident_investigation_agent.db.models import (
    Base,
    EvidenceItem,
    Hypothesis,
    HypothesisEvidence,
    Incident,
    InvestigationRun,
    StatusChange,
    utcnow,
)
from incident_investigation_agent.repositories.cases import open_incident, queue_run
from incident_investigation_agent.services.heartbeat import record_beat
from incident_investigation_agent.services.investigation import (
    TIMEOUT_ERROR,
    WORKER_STOPPED_ERROR,
    claim_available,
    claim_batch,
    execute,
    release_held_runs,
    release_orphaned_runs,
    release_stale_runs,
)
from incident_investigation_agent.worker import release_on_stop
from incident_investigation_agent.services.report import message_text


def test_message_text_reads_strands_blocks():
    result = type(
        "Result",
        (),
        {"message": {"role": "assistant", "content": [{"text": "Vault timeout."}]}},
    )()
    assert message_text(result) == "Vault timeout."


def test_execute_stores_the_note_and_reopens_the_case():
    engine = create_engine(
        "sqlite+pysqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as session:
        incident = open_incident(
            session,
            title="Checkout errors",
            summary="500s after the deploy.",
            service="checkout-api",
            severity="sev1",
            started_at=utcnow(),
        )
        run = queue_run(session, incident, provider="ollama", model_name="llama3.1")
        run_id = run.id
        session.commit()

    def investigate(_settings, store, prompt, _service, _related=()):
        assert "Checkout errors" in prompt
        store.add("hypothesis", "The card vault timed out.", "agent")
        return "Leading cause: vault timeout."

    execute(factory, _settings(), run_id, investigate)

    with factory() as session:
        finished = session.get(InvestigationRun, run_id)
        incident = session.scalars(select(Incident)).one()
        evidence = session.scalars(select(EvidenceItem)).all()
        changes = session.scalars(
            select(StatusChange).order_by(StatusChange.changed_at, StatusChange.id)
        ).all()
    assert finished.status == "completed"
    assert finished.report == "Leading cause: vault timeout."
    assert incident.status == "open"
    assert evidence[0].summary == "The card vault timed out."
    assert [(item.from_status, item.to_status, item.actor) for item in changes] == [
        (None, "open", ""),
        ("open", "investigating", "worker"),
        ("investigating", "open", "worker"),
    ]


def test_execute_stores_a_hypothesis_beside_the_evidence_it_cites():
    engine = create_engine(
        "sqlite+pysqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as session:
        incident = open_incident(
            session,
            title="Checkout errors",
            summary="500s after the deploy.",
            service="checkout-api",
            severity="sev2",
            started_at=datetime(2026, 9, 22, 14, 0, tzinfo=timezone.utc),
        )
        run = queue_run(session, incident, provider="ollama", model_name="llama3.1")
        run_id = run.id
        incident_id = incident.id
        session.commit()

    def investigate(_settings, store, _prompt, _service, _related=()):
        log = store.add(
            "log",
            "2026-09-22T14:02:40Z checkout-api ERROR vault connection timed out",
            "search_logs",
        )
        change = store.add(
            "change",
            "acme/payments-api abc1234 2026-09-22T14:02:11Z set pool size to 4",
            "list_recent_commits",
        )
        return (
            "Impact: checkout returns 500.\n"
            f"Leading cause: the pool change matches the vault timeout. Evidence id: {log.id} {change.id}\n"
            "Alternative: the database host is down.\n"
            "Confidence: high\n"
        )

    execute(factory, _settings(), run_id, investigate)

    with factory() as session:
        leading = session.scalars(select(Hypothesis).where(Hypothesis.role == "leading")).one()
        alternative = session.scalars(select(Hypothesis).where(Hypothesis.role == "alternative")).one()
        links = session.scalars(
            select(HypothesisEvidence)
            .where(HypothesisEvidence.hypothesis_id == leading.id)
            .order_by(HypothesisEvidence.position)
        ).all()
        evidence = {item.source: item for item in session.scalars(select(EvidenceItem)).all()}
    assert leading.status == "hypothesis"
    assert leading.confidence == "high"
    assert leading.incident_id == incident_id
    assert leading.run_id == run_id
    assert "root cause" not in leading.body.lower()
    assert [link.evidence_id for link in links] == [
        evidence["search_logs"].id,
        evidence["list_recent_commits"].id,
    ]
    assert evidence["search_logs"].observed_at is not None
    observed = evidence["search_logs"].observed_at
    if observed.tzinfo is None:
        observed = observed.replace(tzinfo=timezone.utc)
    assert observed == datetime(2026, 9, 22, 14, 2, 40, tzinfo=timezone.utc)
    assert alternative.confidence == "low"
    assert alternative.body.startswith("The evidence for this alternative is missing.")


def test_execute_records_a_failure():
    engine = create_engine(
        "sqlite+pysqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as session:
        incident = open_incident(
            session,
            title="Search timeouts",
            summary="Search started failing.",
            service="search-api",
            severity="sev2",
            started_at=utcnow(),
        )
        run = queue_run(session, incident, provider="ollama", model_name="llama3.1")
        run_id = run.id
        session.commit()

    def investigate(_settings, _store, _prompt, _service, _related=()):
        raise RuntimeError("ollama is not running")

    execute(factory, _settings(), run_id, investigate)

    with factory() as session:
        finished = session.get(InvestigationRun, run_id)
    assert finished.status == "failed"
    assert "ollama is not running" in finished.error


def test_a_run_left_by_a_stopped_worker_can_be_investigated_again():
    engine = create_engine(
        "sqlite+pysqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as session:
        incident = open_incident(
            session,
            title="Checkout errors",
            summary="500s after the deploy.",
            service="checkout-api",
            severity="sev1",
            started_at=utcnow(),
        )
        run = queue_run(session, incident, provider="ollama", model_name="llama3.1")
        run.status = "running"
        run.started_at = utcnow() - timedelta(minutes=30)
        incident.status = "investigating"
        session.commit()

    with factory() as session:
        released = release_stale_runs(session, older_than_minutes=20)
        session.commit()
        finished = session.scalars(select(InvestigationRun)).one()
        incident = session.scalars(select(Incident)).one()
    assert released == 1
    assert finished.status == "failed"
    assert finished.error == TIMEOUT_ERROR
    assert incident.status == "open"


def test_a_deploy_releases_the_run_this_worker_holds():
    engine = create_engine(
        "sqlite+pysqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as session:
        held_case = open_incident(
            session,
            title="Checkout errors",
            summary="500s after the deploy.",
            service="checkout-api",
            severity="sev1",
            started_at=utcnow(),
        )
        held = queue_run(session, held_case, provider="ollama", model_name="llama3.1")
        held.status = "running"
        held.started_at = utcnow() - timedelta(minutes=1)
        held_case.status = "investigating"
        other_case = open_incident(
            session,
            title="Payments latency",
            summary="p99 climbed.",
            service="payments-api",
            severity="sev2",
            started_at=utcnow(),
        )
        other = queue_run(session, other_case, provider="ollama", model_name="llama3.1")
        other.status = "running"
        other.started_at = utcnow() - timedelta(minutes=1)
        other_case.status = "investigating"
        held_id = held.id
        other_id = other.id
        session.commit()

    with factory() as session:
        assert release_stale_runs(session, older_than_minutes=20) == 0
        session.commit()

    released = release_on_stop(factory, [held_id])

    with factory() as session:
        held_run = session.get(InvestigationRun, held_id)
        other_run = session.get(InvestigationRun, other_id)
        cases = {item.service: item.status for item in session.scalars(select(Incident))}
    assert released == 1
    assert held_run.status == "failed"
    assert held_run.error == WORKER_STOPPED_ERROR
    assert cases["checkout-api"] == "open"
    assert other_run.status == "running"
    assert cases["payments-api"] == "investigating"


def test_a_second_finish_leaves_the_first_note():
    engine = create_engine(
        "sqlite+pysqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as session:
        incident = open_incident(
            session,
            title="Checkout errors",
            summary="500s after the deploy.",
            service="checkout-api",
            severity="sev1",
            started_at=utcnow(),
        )
        run = queue_run(session, incident, provider="ollama", model_name="llama3.1")
        run_id = run.id
        session.commit()

    def first(_settings, _store, _prompt, _service, _related=()):
        return "Leading cause: vault timeout."

    def second(_settings, _store, _prompt, _service, _related=()):
        return "Leading cause: a later guess."

    execute(factory, _settings(), run_id, first)
    execute(factory, _settings(), run_id, second)

    with factory() as session:
        finished = session.get(InvestigationRun, run_id)
        incident = session.scalars(select(Incident)).one()
    assert finished.status == "completed"
    assert finished.report == "Leading cause: vault timeout."
    assert finished.error is None
    assert incident.status == "open"


def test_a_note_written_while_the_model_runs_is_kept():
    engine = create_engine(
        "sqlite+pysqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as session:
        incident = open_incident(
            session,
            title="Checkout errors",
            summary="500s after the deploy.",
            service="checkout-api",
            severity="sev1",
            started_at=utcnow(),
        )
        run = queue_run(session, incident, provider="ollama", model_name="llama3.1")
        run_id = run.id
        session.commit()

    def investigate(_settings, _store, _prompt, _service, _related=()):
        from incident_investigation_agent.services.investigation import _finish

        assert _finish(factory, run_id, status="completed", report="Leading cause: vault timeout.")
        return "This note arrived after the first write."

    execute(factory, _settings(), run_id, investigate)

    with factory() as session:
        finished = session.get(InvestigationRun, run_id)
    assert finished.status == "completed"
    assert finished.report == "Leading cause: vault timeout."
    assert finished.error is None


def test_stopping_during_the_note_does_not_put_the_run_back():
    engine = create_engine(
        "sqlite+pysqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as session:
        incident = open_incident(
            session,
            title="Checkout errors",
            summary="500s after the deploy.",
            service="checkout-api",
            severity="sev1",
            started_at=utcnow(),
        )
        run = queue_run(session, incident, provider="ollama", model_name="llama3.1")
        run_id = run.id
        session.commit()

    def investigate(_settings, _store, _prompt, _service, _related=()):
        with factory() as session:
            release_held_runs(session, [run_id])
            session.commit()
        return "This note arrived after the worker stopped."

    execute(factory, _settings(), run_id, investigate)

    with factory() as session:
        finished = session.get(InvestigationRun, run_id)
        incident = session.scalars(select(Incident)).one()
    assert finished.status == "failed"
    assert finished.report is None
    assert finished.error == WORKER_STOPPED_ERROR
    assert incident.status == "open"


def test_a_claim_gives_each_waiting_service_a_slot():
    engine = create_engine(
        "sqlite+pysqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    base = datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)
    with factory() as session:
        for index in range(4):
            incident = open_incident(
                session,
                title=f"Checkout {index}",
                summary="500s after the deploy.",
                service="checkout-api",
                severity="sev1",
                started_at=base,
            )
            run = queue_run(session, incident, provider="ollama", model_name="llama3.1")
            run.created_at = base + timedelta(seconds=index)
        payments = open_incident(
            session,
            title="Payments timeout",
            summary="The vault timed out.",
            service="payments-api",
            severity="sev2",
            started_at=base,
        )
        waiting = queue_run(session, payments, provider="ollama", model_name="llama3.1")
        waiting.created_at = base + timedelta(seconds=30)
        session.commit()
        claimed = claim_batch(session, 4)
        services = [
            session.get(Incident, run.incident_id).service for run in claimed
        ]
        session.commit()
    assert services == [
        "checkout-api",
        "payments-api",
        "checkout-api",
        "checkout-api",
    ]


def test_a_full_in_flight_cap_claims_nothing():
    engine = create_engine(
        "sqlite+pysqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    base = datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)
    with factory() as session:
        for index in range(4):
            incident = open_incident(
                session,
                title=f"Running {index}",
                summary="Already in progress.",
                service="checkout-api",
                severity="sev1",
                started_at=base,
            )
            run = queue_run(session, incident, provider="ollama", model_name="llama3.1")
            run.status = "running"
            run.started_at = base
        waiting = open_incident(
            session,
            title="Still queued",
            summary="Not started.",
            service="payments-api",
            severity="sev2",
            started_at=base,
        )
        queue_run(session, waiting, provider="ollama", model_name="llama3.1")
        session.commit()
        claimed = claim_available(session, batch=4, max_running=4, worker_name="worker-a")
        session.commit()
    assert claimed == []


def test_a_dead_worker_frees_its_running_runs():
    engine = create_engine(
        "sqlite+pysqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    base = datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)
    with factory() as session:
        held = open_incident(
            session,
            title="Held by a dead worker",
            summary="The process is gone.",
            service="checkout-api",
            severity="sev1",
            started_at=base,
        )
        run = queue_run(session, held, provider="ollama", model_name="llama3.1")
        run.status = "running"
        run.started_at = utcnow()
        run.worker_name = "gone-worker"
        live = open_incident(
            session,
            title="Held by a live worker",
            summary="Still beating.",
            service="payments-api",
            severity="sev2",
            started_at=base,
        )
        current = queue_run(session, live, provider="ollama", model_name="llama3.1")
        current.status = "running"
        current.started_at = utcnow()
        current.worker_name = "live-worker"
        record_beat(session, name="live-worker")
        queued = open_incident(
            session,
            title="Waiting",
            summary="Needs a slot.",
            service="checkout-api",
            severity="sev2",
            started_at=base,
        )
        waiting = queue_run(session, queued, provider="ollama", model_name="llama3.1")
        session.commit()
        released = release_orphaned_runs(session)
        claimed = claim_available(session, batch=4, max_running=2, worker_name="live-worker")
        session.commit()
        failed = session.get(InvestigationRun, run.id)
        kept = session.get(InvestigationRun, current.id)
    assert released == 1
    assert failed.status == "failed"
    assert failed.error == WORKER_STOPPED_ERROR
    assert kept.status == "running"
    assert [item.id for item in claimed] == [waiting.id]


def test_a_queued_run_is_claimed_without_a_notification():
    engine = create_engine(
        "sqlite+pysqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    base = datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)
    with factory() as session:
        incident = open_incident(
            session,
            title="Checkout errors",
            summary="500s after the deploy.",
            service="checkout-api",
            severity="sev1",
            started_at=base,
        )
        run = queue_run(session, incident, provider="ollama", model_name="llama3.1")
        session.commit()
        claimed = claim_batch(session, 1, worker_name="worker-a")
        session.commit()
    assert [item.id for item in claimed] == [run.id]
    assert claimed[0].worker_name == "worker-a"
    assert claimed[0].status == "running"


def test_a_claim_fills_spare_slots_from_one_service():
    engine = create_engine(
        "sqlite+pysqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    base = datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)
    with factory() as session:
        for index in range(3):
            incident = open_incident(
                session,
                title=f"Checkout {index}",
                summary="500s after the deploy.",
                service="checkout-api",
                severity="sev1",
                started_at=base,
            )
            run = queue_run(session, incident, provider="ollama", model_name="llama3.1")
            run.created_at = base + timedelta(seconds=index)
        session.commit()
        claimed = claim_batch(session, 4)
        session.commit()
    assert len(claimed) == 3
    assert all(run.status == "running" for run in claimed)


def _settings() -> Settings:
    return Settings(
        model_provider="ollama",
        ollama_host="http://localhost:11434",
        ollama_model="llama3.1",
        bedrock_model_id="test-model",
        aws_region="us-west-2",
        log_dir=Path("examples/logs"),
        case_dir=Path(".case"),
        database_url="sqlite+pysqlite://",
    )
