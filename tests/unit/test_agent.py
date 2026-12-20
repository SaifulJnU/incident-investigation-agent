from pathlib import Path

from incident_investigation_agent.core.config import Settings
from incident_investigation_agent.infrastructure.file_case import CaseStore
from incident_investigation_agent.services.agent import (
    NUDGE,
    SearchBudget,
    agent_prompt,
    investigate_case,
    search_tools,
    source_lines,
    uncovered,
)


def test_the_prompt_names_the_services_and_the_sources():
    text = agent_prompt(
        ("checkout-api", "payments-api"),
        (
            "- search_cloudwatch: CloudWatch, logs.",
            "- list_recent_commits: GitHub, recent changes.",
        ),
        ("- checkout-api depends on payments-api.",),
    )
    assert "checkout-api, payments-api" in text
    assert "search_cloudwatch" in text
    assert "list_recent_commits" in text
    assert "every log source" in text
    assert "then the diff" in text
    assert "pull request" in text
    assert "error rate" in text
    assert "checkout-api depends on payments-api" in text
    assert "not inferred" in text
    assert "You can only read." in text
    assert "evidence id" in text
    assert "last step" in text
    assert "computed gap" in text


def test_each_connector_is_listed_as_its_own_source(tmp_path):
    settings = _settings(tmp_path, connectors=("local_logs", "cloudwatch"))
    lines = source_lines(settings)
    assert any(line.startswith("- search_logs: Local logs, logs.") for line in lines)
    assert any(line.startswith("- search_cloudwatch: CloudWatch, logs.") for line in lines)
    assert "another log source" in " ".join(lines)


def test_a_skipped_source_and_service_are_sent_back(tmp_path):
    settings = _settings(tmp_path, connectors=("local_logs", "cloudwatch"))
    store = CaseStore(tmp_path / "case")
    store.add("log", "CloudWatch checkout-api: no events.", "search_cloudwatch")
    gap = uncovered(store, ("checkout-api", "payments-api"), settings)
    assert gap is not None
    assert "search_logs (Local logs)" in gap
    assert "payments-api" in gap
    assert "checkout-api" not in gap.split("You have not read ", 1)[1]


def test_a_search_stores_the_line_and_refuses_another_service(tmp_path):
    checkout = tmp_path / "checkout-api"
    checkout.mkdir()
    (checkout / "api.log").write_text("ERROR timeout vault\n", encoding="utf-8")
    settings = _settings(tmp_path)
    store = CaseStore(tmp_path / "case")
    budget = SearchBudget(4)
    tools = search_tools(settings, store, ("checkout-api", "payments-api"), None, budget)
    search = tools[0]
    refused = search(service="catalog-api", query="timeout")
    assert "cannot search" in refused
    assert store.list() == []
    found = search(service="checkout-api", query="timeout")
    assert "timeout" in found
    assert found.startswith("Local logs checkout-api:")
    assert store.list()[0].source == "search_logs"
    assert f"Evidence id: {store.list()[0].id}" in found
    assert budget.used == 1


def test_the_search_budget_stops_the_next_call(tmp_path):
    checkout = tmp_path / "checkout-api"
    checkout.mkdir()
    (checkout / "api.log").write_text("ERROR timeout\n", encoding="utf-8")
    settings = _settings(tmp_path, max_connector_calls=1)
    store = CaseStore(tmp_path / "case")
    budget = SearchBudget(settings.max_connector_calls)
    search = search_tools(settings, store, ("checkout-api",), None, budget)[0]
    assert "timeout" in search(service="checkout-api", query="timeout")
    stopped = search(service="checkout-api", query="vault")
    assert "search limit" in stopped
    assert any(item.summary == stopped for item in store.list())
    assert budget.used == 1


def test_a_later_step_waits_until_the_earlier_one_was_called(tmp_path):
    checkout = tmp_path / "checkout-api"
    checkout.mkdir()
    (checkout / "api.log").write_text("ERROR timeout vault\n", encoding="utf-8")
    settings = _settings(
        tmp_path,
        app_env="prod",
        connectors=("local_logs", "datadog", "github"),
        github_token="gh-secret-token",
        github_org="acme",
    )
    store = CaseStore(tmp_path / "case")
    budget = SearchBudget(4)
    tools = search_tools(settings, store, ("checkout-api",), None, budget)
    error_rate, metric, _datadog, logs, commits, pull, diff = tools

    assert "query_datadog_error_rate" in logs(service="checkout-api", query="timeout")
    assert "query_datadog_metric" in logs(service="checkout-api", query="timeout")
    assert "query_datadog_metric" in commits(service="checkout-api")
    assert "query_datadog_metric" in pull(service="checkout-api", query="abc1234")
    assert "query_datadog_metric" in diff(service="checkout-api", query="abc1234")
    assert budget.used == 0
    assert store.list() == []
    assert "gh-secret-token" not in logs(service="checkout-api", query="timeout")

    store.add("symptom", "Datadog error rate was not queried.", "query_datadog_error_rate")
    store.add("symptom", "Datadog last=1 peak=2", "query_datadog_metric")
    found = logs(service="checkout-api", query="timeout")
    assert "vault" in found
    assert budget.used == 1

    store.add("log", "Datadog checkout-api: no lines.", "search_datadog")
    assert "list_recent_commits" in pull(service="checkout-api", query="abc1234")
    assert "list_recent_commits" in diff(service="checkout-api", query="abc1234")
    assert budget.used == 1
    assert metric.__name__ == "query_datadog_metric"
    assert error_rate.__name__ == "query_datadog_error_rate"
    assert pull.__name__ == "read_pull_request"


def test_logs_wait_for_the_local_metric(tmp_path):
    checkout = tmp_path / "checkout-api"
    checkout.mkdir()
    (checkout / "api.log").write_text("ERROR timeout vault\n", encoding="utf-8")
    metric_dir = tmp_path / "metrics"
    series = metric_dir / "checkout-api"
    series.mkdir(parents=True)
    (series / "metric.txt").write_text(
        "2026-09-22T14:03:15Z latency_ms 3010\n",
        encoding="utf-8",
    )
    settings = _settings(
        tmp_path,
        connectors=("local_logs", "local_metrics"),
        metric_dir=metric_dir,
    )
    store = CaseStore(tmp_path / "case")
    budget = SearchBudget(4)
    error_rate, latency, logs = search_tools(settings, store, ("checkout-api",), None, budget)
    refused = logs(service="checkout-api", query="timeout")
    assert "query_local_latency" in refused
    assert "query_local_error_rate" in refused
    assert budget.used == 0
    assert store.list() == []
    missing = error_rate(service="checkout-api")
    assert "No error_rate points for checkout-api." in missing
    assert "8%" not in missing
    found = latency(service="checkout-api")
    assert "last=3010" in found
    assert "peak=3010" in found
    assert budget.used == 2
    assert "vault" in logs(service="checkout-api", query="timeout")


def test_kubernetes_waits_for_the_logs(tmp_path):
    checkout = tmp_path / "checkout-api"
    checkout.mkdir()
    (checkout / "api.log").write_text("ERROR timeout vault\n", encoding="utf-8")
    k8s_dir = tmp_path / "k8s"
    events = k8s_dir / "checkout-api"
    events.mkdir(parents=True)
    (events / "events.txt").write_text(
        "2026-09-22T14:03:15Z checkout-api ERROR status=500\n",
        encoding="utf-8",
    )
    settings = _settings(
        tmp_path,
        connectors=("local_logs", "kubernetes"),
        k8s_dir=k8s_dir,
    )
    store = CaseStore(tmp_path / "case")
    budget = SearchBudget(4)
    logs, kube = search_tools(settings, store, ("checkout-api",), None, budget)
    refused = kube(service="checkout-api")
    assert "search_logs" in refused
    assert budget.used == 0
    assert "vault" in logs(service="checkout-api", query="timeout")
    found = kube(service="checkout-api")
    assert "checkout-api ERROR status=500" in found
    assert budget.used == 2


def test_a_note_without_a_search_is_asked_once_to_search(monkeypatch, tmp_path):
    prompts = []

    class FakeAgent:
        def __call__(self, prompt, **kwargs):
            prompts.append((prompt, kwargs.get("structured_output_model")))
            return "Impact: unknown."

    monkeypatch.setattr(
        "incident_investigation_agent.services.agent.Agent",
        lambda **_kwargs: FakeAgent(),
    )
    note = investigate_case(
        _settings(tmp_path),
        CaseStore(tmp_path / "case"),
        "Checkout is failing.",
        "checkout-api",
    )
    assert note == "Impact: unknown."
    assert prompts[1][0] == NUDGE
    assert prompts[0][1].__name__ == "InvestigationReport"


def _settings(log_dir: Path, **overrides) -> Settings:
    values = dict(
        model_provider="ollama",
        ollama_host="http://localhost:11434",
        ollama_model="llama3.1",
        bedrock_model_id="test-model",
        aws_region="us-west-2",
        log_dir=log_dir,
        case_dir=log_dir,
        database_url="sqlite+pysqlite://",
        app_env="local",
        connectors=("local_logs",),
    )
    values.update(overrides)
    return Settings(**values)
