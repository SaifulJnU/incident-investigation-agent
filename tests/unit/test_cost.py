from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from incident_investigation_agent.core.config import Settings
from incident_investigation_agent.db.models import Base, InvestigationRun, utcnow
from incident_investigation_agent.repositories.cases import open_incident, queue_run
from incident_investigation_agent.services.cost import (
    RunUsage,
    cost_usd,
    remember_usage,
    usage_from_metrics,
)
from incident_investigation_agent.services.investigation import execute

_NOTE = "Leading cause: vault timeout. Token sk-live-secret stays in the note."


class _Metrics:
    def __init__(self, usage):
        self.accumulated_usage = usage


def _settings(**rates) -> Settings:
    settings = Settings(
        model_provider="ollama",
        ollama_host="http://localhost:11434",
        ollama_model="llama3.1",
        bedrock_model_id="test-model",
        aws_region="us-west-2",
        log_dir=Path("examples/logs"),
        case_dir=Path(".case"),
        database_url="sqlite+pysqlite://",
    )
    if rates:
        return replace(settings, **rates)
    return settings


def _factory():
    engine = create_engine(
        "sqlite+pysqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False)


def _run(factory, settings, investigate):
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
    execute(factory, settings, run_id, investigate)
    with factory() as session:
        return session.get(InvestigationRun, run_id)


def test_tokens_are_read_from_the_provider_and_the_note_is_not():
    usage = usage_from_metrics(
        _Metrics(
            {
                "inputTokens": 120,
                "outputTokens": 40,
                "prompt": _NOTE,
            }
        )
    )
    assert usage == RunUsage(120, 40)
    assert usage_from_metrics(_Metrics({"inputTokens": 0, "outputTokens": 0})) is None
    assert usage_from_metrics(_Metrics({"inputTokens": _NOTE, "outputTokens": 4})) is None


def test_a_price_of_zero_does_not_invent_a_cost():
    usage = RunUsage(120, 40)
    assert cost_usd(usage, Decimal("0"), Decimal("0")) is None
    assert cost_usd(None, Decimal("3"), Decimal("15")) is None
    assert cost_usd(usage, Decimal("3"), Decimal("15")) == Decimal("0.000960")


def test_a_bad_price_is_refused(monkeypatch):
    monkeypatch.setenv("AUTH_MODE", "oidc")
    monkeypatch.setenv("OIDC_ISSUER", "https://login.example.com")
    monkeypatch.setenv("MODEL_INPUT_PER_MILLION", "free")
    with pytest.raises(ValueError, match="MODEL_INPUT_PER_MILLION"):
        Settings.from_env()


def test_a_finished_run_stores_the_tokens_and_the_priced_cost():
    def investigate(*_args):
        remember_usage(RunUsage(120, 40))
        return _NOTE

    run = _run(
        _factory(),
        _settings(
            model_input_per_million=Decimal("3"),
            model_output_per_million=Decimal("15"),
        ),
        investigate,
    )
    assert run is not None
    assert run.input_tokens == 120
    assert run.output_tokens == 40
    assert Decimal(run.cost_usd) == Decimal("0.000960")
    assert _NOTE in (run.report or "")
    assert "sk-live-secret" not in f"{run.input_tokens} {run.output_tokens} {run.cost_usd}"


def test_tokens_without_a_price_leave_the_cost_empty():
    def investigate(*_args):
        remember_usage(RunUsage(10, 2))
        return "Leading cause: vault timeout."

    run = _run(_factory(), _settings(), investigate)
    assert run is not None
    assert run.input_tokens == 10
    assert run.output_tokens == 2
    assert run.cost_usd is None


def test_a_run_that_reports_no_tokens_stores_no_cost():
    remember_usage(RunUsage(9, 9))
    run = _run(_factory(), _settings(), lambda *_args: "Leading cause: vault timeout.")
    assert run is not None
    assert run.input_tokens is None
    assert run.output_tokens is None
    assert run.cost_usd is None
