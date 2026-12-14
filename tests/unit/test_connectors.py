from email.message import Message
from io import BytesIO
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlparse

import pytest

from incident_investigation_agent.core.config import Settings, enabled_connectors
from incident_investigation_agent.infrastructure.connectors.cloudwatch import search_cloudwatch_logs
from incident_investigation_agent.infrastructure.connectors.datadog import (
    query_datadog_error_rate,
    query_datadog_metric,
    search_datadog_logs,
)
from incident_investigation_agent.infrastructure.connectors.github import list_commits, read_pull
from incident_investigation_agent.infrastructure.connectors.http import (
    ConnectorError,
    RateLimited,
    request_json,
)
from incident_investigation_agent.infrastructure.connectors.loki import search_loki_logs
from incident_investigation_agent.infrastructure.connectors.local_logs import search_local_logs
from incident_investigation_agent.infrastructure.connectors.local_metrics import (
    query_local_error_rate,
    query_local_latency,
    query_local_metric,
)
from incident_investigation_agent.infrastructure.connectors.mcp import search_mcp
from incident_investigation_agent.infrastructure.connectors.registry import connector_tools


def _settings(**overrides) -> Settings:
    values = dict(
        model_provider="ollama",
        ollama_host="http://localhost:11434",
        ollama_model="llama3.1",
        bedrock_model_id="test-model",
        aws_region="us-west-2",
        log_dir=Path("examples/logs"),
        case_dir=Path(".case"),
        database_url="sqlite+pysqlite://",
    )
    values.update(overrides)
    return Settings(**values)


def test_local_search_stays_inside_the_service(tmp_path):
    (tmp_path / "checkout-api").mkdir()
    (tmp_path / "checkout-api" / "api.log").write_text("ERROR vault timeout\n", encoding="utf-8")
    (tmp_path / "catalog-api").mkdir()
    (tmp_path / "catalog-api" / "api.log").write_text("ERROR catalog secret\n", encoding="utf-8")
    settings = _settings(log_dir=tmp_path, app_env="local")
    result = search_local_logs(settings, "checkout-api", "secret", 10)
    assert "catalog secret" not in result
    assert result.startswith("No lines matched")


def test_the_checkout_metric_repeats_the_latency_on_the_sample_log():
    import re

    log = Path("examples/logs/checkout-api/api.log").read_text(encoding="utf-8")
    points = re.findall(r"^(\S+) checkout-api .* latency_ms=(\d+)$", log, re.M)
    assert points == [
        ("2026-09-22T13:58:01Z", "140"),
        ("2026-09-22T14:03:15Z", "3010"),
    ]
    metric = Path("examples/metrics/checkout-api/metric.txt").read_text(encoding="utf-8")
    assert metric.strip() == "\n".join(f"{stamp} latency_ms {value}" for stamp, value in points)
    settings = _settings(metric_dir=Path("examples/metrics"))
    text = query_local_latency(settings, "checkout-api")
    assert text == (
        "2026-09-22T13:58:01Z local metric checkout-api latency_ms=140\n"
        "2026-09-22T14:03:15Z local metric checkout-api latency_ms=3010 last=3010 peak=3010"
    )
    rate = query_local_error_rate(settings, "checkout-api")
    assert rate == "No error_rate points for checkout-api."
    assert "8" not in rate
    assert query_local_metric(settings, "payments-api") == "No local metric for payments-api."


def test_a_local_metric_stays_inside_the_service_and_skips_a_bad_point(tmp_path):
    checkout = tmp_path / "checkout-api"
    checkout.mkdir()
    (checkout / "metric.txt").write_text(
        "\n".join(
            [
                "not a point",
                "2026-09-22T14:02:00Z latency_ms 10",
                "2026-09-22T14:03:00Z latency_ms 4",
                "2026-09-22T14:04:00Z error_rate 8",
                "2026-09-22T14:01:00Z dropped_ms 1",
                "2026-09-22T14:05:00Z other_ms 9",
            ]
        ),
        encoding="utf-8",
    )
    (tmp_path / "payments-api").mkdir()
    (tmp_path / "payments-api" / "metric.txt").write_text(
        "2026-09-22T14:02:00Z latency_ms 999\n",
        encoding="utf-8",
    )
    settings = _settings(metric_dir=tmp_path)
    text = query_local_metric(settings, "checkout-api")
    assert "latency_ms=10" in text
    assert "latency_ms=4 last=4 peak=10" in text
    assert "error_rate=8 last=8 peak=8" in text
    assert "dropped_ms=1" in text
    assert "other_ms" not in text
    assert "One more series for checkout-api was left off." in text
    assert "999" not in text
    assert query_local_metric(settings, "../checkout-api") == (
        "No service is set on this case, so the local metric was not read."
    )


def test_prod_enables_company_connectors():
    names = enabled_connectors("prod", ())
    assert names == ("cloudwatch", "datadog", "loki", "github")
    tools = connector_tools(_settings(app_env="prod"), "checkout-api")
    assert [tool.tool_name for tool in tools] == [
        "search_cloudwatch",
        "search_datadog",
        "query_datadog_metric",
        "query_datadog_error_rate",
        "search_loki",
        "list_recent_commits",
        "read_pull_request",
        "read_commit_diff",
    ]


def test_connectors_override_the_env_default():
    assert enabled_connectors("prod", ("github",)) == ("github",)
    assert enabled_connectors("local", ("cloudwatch",)) == ("cloudwatch",)


def test_cloudwatch_client_bounds_the_call(monkeypatch):
    captured = {}

    def fake_client(service, **kwargs):
        captured["service"] = service
        captured["kwargs"] = kwargs
        return object()

    import boto3

    monkeypatch.setattr(boto3, "client", fake_client)
    from incident_investigation_agent.infrastructure.connectors.cloudwatch import logs_client

    logs_client("us-west-2", timeout=12)
    assert captured["service"] == "logs"
    config = captured["kwargs"]["config"]
    assert config.connect_timeout == 12
    assert config.read_timeout == 12
    assert config.retries["max_attempts"] == 2


def test_cloudwatch_failure_drops_a_token_that_is_not_an_http_body(monkeypatch):
    class _Client:
        def filter_log_events(self, **kwargs):
            raise RuntimeError("denied AKIAIOSFODNN7EXAMPLE for dd-secret-token-value")

    monkeypatch.setattr(
        "incident_investigation_agent.infrastructure.connectors.cloudwatch.logs_client",
        lambda region, endpoint_url="", timeout=15: _Client(),
    )
    settings = _settings(
        app_env="prod",
        cloudwatch_log_group_prefix="/aws/ecs/",
        datadog_api_key="dd-secret-token-value",
    )
    result = search_cloudwatch_logs(settings, "checkout-api", "timeout", 5)
    assert result.startswith("CloudWatch search failed")
    assert "AKIAIOSFODNN7EXAMPLE" not in result
    assert "dd-secret-token-value" not in result
    assert "[redacted]" in result


def test_cloudwatch_reports_a_missing_log_group():
    result = search_cloudwatch_logs(_settings(app_env="prod"), "checkout-api", "timeout", 5)
    assert "CLOUDWATCH_LOG_GROUP_PREFIX" in result


def test_cloudwatch_reads_the_mapped_group(monkeypatch):
    class _Client:
        def filter_log_events(self, **kwargs):
            assert kwargs["logGroupName"] == "/aws/ecs/checkout-api"
            assert kwargs["filterPattern"] == "timeout"
            return {"events": [{"message": "vault timeout"}]}

    monkeypatch.setattr(
        "incident_investigation_agent.infrastructure.connectors.cloudwatch.logs_client",
        lambda region, endpoint_url="", timeout=15: _Client(),
    )
    settings = _settings(app_env="prod", cloudwatch_log_group_prefix="/aws/ecs/")
    result = search_cloudwatch_logs(settings, "checkout-api", "timeout", 5)
    assert "vault timeout" in result
    assert "/aws/ecs/checkout-api" in result


def test_datadog_scopes_the_query_and_hides_the_key(monkeypatch):
    seen = {}

    def fake(url, method="GET", headers=None, payload=None, timeout=15):
        seen["url"] = url
        seen["payload"] = payload
        seen["key"] = headers["DD-API-KEY"]
        return {"data": [{"attributes": {"message": "vault timeout"}}]}

    monkeypatch.setattr(
        "incident_investigation_agent.infrastructure.connectors.datadog.request_json",
        fake,
    )
    settings = _settings(
        app_env="prod",
        datadog_api_key="secret-key",
        datadog_app_key="secret-app",
        datadog_site="datadoghq.eu",
    )
    result = search_datadog_logs(settings, "checkout-api", "timeout", 5)
    assert seen["url"] == "https://api.datadoghq.eu/api/v2/logs/events/search"
    assert seen["payload"]["filter"]["query"] == "service:checkout-api timeout"
    assert seen["key"] == "secret-key"
    assert "vault timeout" in result
    assert "secret-key" not in result


def test_datadog_names_the_missing_setting():
    result = search_datadog_logs(_settings(app_env="prod"), "checkout-api", "timeout", 5)
    assert result == "Datadog is not configured. Set DATADOG_API_KEY."


_METRIC = "sum:trace.servlet.request.errors{service:SERVICE}.as_count()"


def test_datadog_metric_quotes_last_and_peak_for_this_service(monkeypatch):
    seen = {}

    def fake(url, method="GET", headers=None, payload=None, timeout=15):
        seen["url"] = url
        seen["method"] = method
        seen["payload"] = payload
        seen["key"] = headers["DD-API-KEY"]
        return {
            "status": "ok",
            "series": [
                {
                    "metric": "trace.servlet.request.errors",
                    "pointlist": [[1, 4], [2, None], [3, 12.5], [4, 9]],
                }
            ],
        }

    monkeypatch.setattr(
        "incident_investigation_agent.infrastructure.connectors.datadog.request_json",
        fake,
    )
    settings = _settings(
        app_env="prod",
        datadog_api_key="secret-key",
        datadog_app_key="secret-app",
        datadog_site="datadoghq.eu",
        datadog_metric=_METRIC,
    )
    result = query_datadog_metric(settings, "checkout-api")
    parsed = parse_qs(urlparse(seen["url"]).query)
    assert seen["url"].startswith("https://api.datadoghq.eu/api/v1/query?")
    assert seen["method"] == "GET"
    assert seen["payload"] is None
    assert seen["key"] == "secret-key"
    assert parsed["query"] == ["sum:trace.servlet.request.errors{service:checkout-api}.as_count()"]
    assert "payments" not in parsed["query"][0]
    assert result == (
        "datadog metric service:checkout-api trace.servlet.request.errors: "
        "last=9 peak=12.5 during the last 60 minutes."
    )
    assert "secret-key" not in result


def test_datadog_metric_uses_the_case_start(monkeypatch):
    from datetime import datetime, timezone

    seen = {}

    def fake(url, method="GET", headers=None, payload=None, timeout=15):
        seen["url"] = url
        return {"series": []}

    monkeypatch.setattr(
        "incident_investigation_agent.infrastructure.connectors.datadog.request_json",
        fake,
    )
    settings = _settings(
        app_env="prod",
        datadog_api_key="secret-key",
        datadog_app_key="secret-app",
        datadog_metric=_METRIC,
    )
    started = datetime(2026, 9, 22, 14, 2, tzinfo=timezone.utc)
    result = query_datadog_metric(settings, "checkout-api", started_at=started)
    parsed = parse_qs(urlparse(seen["url"]).query)
    assert parsed["from"] == [str(int(started.timestamp()))]
    assert parsed["to"] == [str(int(started.timestamp()) + 60 * 60)]
    assert "No Datadog points for service:checkout-api during 60 minutes from 2026-09-22T14:02:00Z." == result


def test_datadog_metric_refuses_a_query_that_names_another_service(monkeypatch):
    def fake(url, method="GET", headers=None, payload=None, timeout=15):
        raise AssertionError(url)

    monkeypatch.setattr(
        "incident_investigation_agent.infrastructure.connectors.datadog.request_json",
        fake,
    )
    settings = _settings(
        app_env="prod",
        datadog_api_key="secret-key",
        datadog_app_key="secret-app",
        datadog_metric="sum:errors{service:payments-api}.as_count()",
    )
    unnamed = query_datadog_metric(settings, "checkout-api")
    assert "was not called" in unnamed
    assert "payments-api" not in unnamed
    other = _settings(
        app_env="prod",
        datadog_api_key="secret-key",
        datadog_app_key="secret-app",
        datadog_metric="sum:errors{service:SERVICE,service:payments-api}.as_count()",
    )
    refused = query_datadog_metric(other, "checkout-api")
    assert refused == "Datadog metric query reads another service, so it was not called."


def test_an_unset_datadog_error_rate_is_not_invented(monkeypatch):
    def fake(url, method="GET", headers=None, payload=None, timeout=15):
        raise AssertionError(url)

    monkeypatch.setattr(
        "incident_investigation_agent.infrastructure.connectors.datadog.request_json",
        fake,
    )
    settings = _settings(
        app_env="prod",
        datadog_api_key="secret-key",
        datadog_app_key="secret-app",
    )
    assert query_datadog_error_rate(settings, "checkout-api") == (
        "Datadog error rate was not queried. Set DATADOG_ERROR_METRIC."
    )
    named = _settings(
        app_env="prod",
        datadog_api_key="secret-key",
        datadog_app_key="secret-app",
        datadog_error_metric="sum:errors{service:payments-api}.as_count()",
    )
    refused = query_datadog_error_rate(named, "checkout-api")
    assert "was not called" in refused
    assert "payments-api" not in refused


def test_datadog_metric_names_an_unset_query():
    settings = _settings(
        app_env="prod",
        datadog_api_key="secret-key",
        datadog_app_key="secret-app",
    )
    assert query_datadog_metric(settings, "checkout-api") == (
        "Datadog metrics were not queried. Set DATADOG_METRIC."
    )


def test_loki_scopes_the_label(monkeypatch):
    seen = {}

    def fake(url, method="GET", headers=None, payload=None, timeout=15):
        seen["url"] = url
        seen["auth"] = headers.get("Authorization", "")
        return {"data": {"result": [{"values": [["1", "vault timeout"]]}]}}

    monkeypatch.setattr(
        "incident_investigation_agent.infrastructure.connectors.loki.request_json",
        fake,
    )
    settings = _settings(app_env="prod", loki_url="https://loki.example.com", loki_token="loki-secret")
    result = search_loki_logs(settings, "checkout-api", "timeout", 5)
    logql = parse_qs(urlparse(seen["url"]).query)["query"][0]
    assert logql == '{service="checkout-api"} |= "timeout"'
    assert "loki-secret" not in result
    assert "vault timeout" in result
    assert seen["auth"] == "Bearer loki-secret"


def test_github_uses_the_org_and_hides_the_token(monkeypatch):
    seen = {}

    def fake(url, method="GET", headers=None, payload=None, timeout=15):
        seen["url"] = url
        seen["auth"] = headers["Authorization"]
        return [{"sha": "abc1234def", "commit": {"message": "deploy payments", "author": {"date": "2026-09-23T12:00:00Z"}}}]

    monkeypatch.setattr(
        "incident_investigation_agent.infrastructure.connectors.github.request_json",
        fake,
    )
    settings = _settings(app_env="prod", github_token="gh-secret", github_org="acme")
    result = list_commits(settings, "checkout-api", 5)
    assert "/repos/acme/checkout-api/commits?" in seen["url"]
    assert seen["auth"] == "Bearer gh-secret"
    assert "deploy payments" in result
    assert "gh-secret" not in result


def test_github_names_the_missing_token():
    result = list_commits(_settings(app_env="prod", github_org="acme"), "checkout-api")
    assert result == "GitHub is not configured. Set GITHUB_TOKEN."


def test_a_pull_request_is_read_for_one_commit(monkeypatch):
    seen = {}

    def fake(url, method="GET", headers=None, payload=None, timeout=15):
        seen["url"] = url
        seen["auth"] = headers["Authorization"]
        return [
            {
                "number": 17,
                "title": "set the database pool size to 2",
                "state": "closed",
                "merged_at": "2026-09-22T14:01:50Z",
            }
        ]

    monkeypatch.setattr(
        "incident_investigation_agent.infrastructure.connectors.github.request_json",
        fake,
    )
    settings = _settings(app_env="prod", github_token="gh-secret", github_org="acme")
    result = read_pull(settings, "payments-api", "abc1234")
    assert "/repos/acme/payments-api/commits/abc1234/pulls" in seen["url"]
    assert seen["auth"] == "Bearer gh-secret"
    assert result == (
        "acme/payments-api #17 merged 2026-09-22T14:01:50Z set the database pool size to 2"
    )
    assert "gh-secret" not in result


def test_the_sample_pull_request_matches_the_sample_commit():
    settings = _settings(app_env="local", change_dir=Path("examples/changes"))
    text = read_pull(settings, "payments-api", "abc1234")
    assert text == (
        "local/payments-api #17 merged 2026-09-22T14:01:50Z set the database pool size to 2"
    )
    assert read_pull(settings, "checkout-api", "abc1234") == (
        "No pull request for abc1234 on checkout-api."
    )
    assert read_pull(
        _settings(app_env="prod", github_org="acme"),
        "payments-api",
        "abc1234",
    ) == "GitHub is not configured. Set GITHUB_TOKEN."


class _Body:
    def __init__(self, raw: bytes) -> None:
        self.raw = raw

    def read(self, _limit: int = -1) -> bytes:
        return self.raw

    def __enter__(self):
        return self

    def __exit__(self, *_args) -> bool:
        return False


def _headers(**items: str) -> Message:
    message = Message()
    for key, value in items.items():
        message[key] = value
    return message


def test_a_rate_limit_waits_once_then_keeps_the_next_body(monkeypatch):
    secret = "quota-secret-body"
    calls = {"n": 0}

    def open_url(request, timeout):
        calls["n"] += 1
        if calls["n"] == 1:
            raise HTTPError(
                request.full_url,
                429,
                "slow",
                _headers(**{"retry-after": "60"}),
                BytesIO(f"limited {secret}".encode()),
            )
        return _Body(b'{"ok": true}')

    waits: list[float] = []
    monkeypatch.setattr(
        "incident_investigation_agent.infrastructure.connectors.http.urlopen",
        open_url,
    )
    result = request_json(
        "https://api.example.com/logs",
        headers={"DD-API-KEY": "dd-secret-token-value"},
        pause=waits.append,
    )
    assert result == {"ok": True}
    assert calls["n"] == 2
    assert waits == [2.0]
    assert secret not in str(result)


def test_a_second_rate_limit_drops_the_body(monkeypatch):
    secret = "quota-secret-body"

    def open_url(request, timeout):
        raise HTTPError(
            request.full_url,
            403,
            "slow",
            _headers(**{"x-ratelimit-remaining": "0"}),
            BytesIO(f"limited {secret}".encode()),
        )

    waits: list[float] = []
    monkeypatch.setattr(
        "incident_investigation_agent.infrastructure.connectors.http.urlopen",
        open_url,
    )
    with pytest.raises(RateLimited) as caught:
        request_json("https://api.github.com/repos/acme/checkout/commits", pause=waits.append)
    assert str(caught.value) == "The source was rate limited."
    assert secret not in str(caught.value)
    assert len(waits) == 1
    assert waits[0] == 0.5


def test_datadog_loki_and_github_name_a_rate_limit_without_the_body(monkeypatch):
    def limited(*_args, **_kwargs):
        raise RateLimited()

    monkeypatch.setattr(
        "incident_investigation_agent.infrastructure.connectors.datadog.request_json",
        limited,
    )
    monkeypatch.setattr(
        "incident_investigation_agent.infrastructure.connectors.loki.request_json",
        limited,
    )
    monkeypatch.setattr(
        "incident_investigation_agent.infrastructure.connectors.github.request_json",
        limited,
    )
    datadog = search_datadog_logs(
        _settings(app_env="prod", datadog_api_key="dd-secret-token-value", datadog_app_key="app-secret"),
        "checkout-api",
        "timeout",
        5,
    )
    loki = search_loki_logs(
        _settings(loki_url="https://loki.example.com", loki_token="loki-secret-token"),
        "checkout-api",
        "timeout",
        5,
    )
    github = list_commits(
        _settings(app_env="prod", github_token="gh-secret-token", github_org="acme"),
        "checkout-api",
    )
    assert datadog == "Datadog was rate limited, so this query was not finished."
    assert loki == "Loki was rate limited, so this query was not finished."
    assert github == "GitHub was rate limited, so this query was not finished."
    assert "secret" not in datadog
    assert "secret" not in loki
    assert "secret" not in github


def test_http_error_does_not_keep_a_header_secret(monkeypatch):
    secret = "dd-secret-token-value"

    def boom(request, timeout):
        raise HTTPError(
            request.full_url,
            403,
            "no",
            None,
            BytesIO(f"rejected {secret}".encode()),
        )

    monkeypatch.setattr(
        "incident_investigation_agent.infrastructure.connectors.http.urlopen",
        boom,
    )
    with pytest.raises(ConnectorError) as caught:
        request_json("https://api.example.com/logs", headers={"DD-API-KEY": secret})
    assert secret not in str(caught.value)
    assert "[redacted]" in str(caught.value)


def test_http_error_redacts_a_token_that_was_not_a_header(monkeypatch):
    token = "ghp_abcdefghijklmnopqrstuvwxyz"

    def boom(request, timeout):
        raise URLError(f"connection failed Bearer {token}")

    monkeypatch.setattr(
        "incident_investigation_agent.infrastructure.connectors.http.urlopen",
        boom,
    )
    with pytest.raises(ConnectorError) as caught:
        request_json("https://api.example.com/logs", headers={"Accept": "application/json"})
    assert token not in str(caught.value)
    assert "Bearer [redacted]" in str(caught.value)


def test_mcp_calls_only_the_tool_mapped_to_this_service(monkeypatch):
    calls = []

    def fake(url, payload, headers, timeout, secrets):
        calls.append((payload, headers))
        if payload.get("method") == "tools/call":
            return {
                "result": {"content": [{"type": "text", "text": "vault timeout mcp-secret-token"}]}
            }, "session-1"
        return {"result": {}}, "session-1"

    monkeypatch.setattr(
        "incident_investigation_agent.infrastructure.connectors.mcp._exchange",
        fake,
    )
    settings = _settings(
        app_env="prod",
        mcp_url="https://mcp.example.com/rpc",
        mcp_token="mcp-secret-token",
        mcp_tools="checkout-api=search_checkout,payments-api=search_payments",
    )
    result = search_mcp(settings, "checkout-api", "timeout", 5)
    tool_calls = [payload for payload, _ in calls if payload.get("method") == "tools/call"]
    assert len(tool_calls) == 1
    assert tool_calls[0]["params"]["name"] == "search_checkout"
    assert tool_calls[0]["params"]["arguments"]["service"] == "checkout-api"
    assert tool_calls[0]["params"]["arguments"]["query"] == "timeout"
    sent = [headers for payload, headers in calls if payload.get("method") == "tools/call"][0]
    assert sent["Mcp-Session-Id"] == "session-1"
    assert "vault timeout" in result
    assert "mcp-secret-token" not in result
    assert "[redacted]" in result


def test_mcp_does_not_call_a_tool_that_reads_another_service():
    settings = _settings(
        mcp_url="https://mcp.example.com",
        mcp_tools="checkout-api=search_payments,payments-api=search_payments",
    )
    result = search_mcp(settings, "checkout-api", "timeout", 5)
    assert result == "MCP tool search_payments reads another service, so it was not called."


def test_mcp_does_not_call_a_write_tool():
    settings = _settings(
        mcp_url="https://mcp.example.com",
        mcp_tools="checkout-api=push_deploy",
    )
    result = search_mcp(settings, "checkout-api", "timeout", 5)
    assert result == "MCP tool push_deploy is not read-only, so it was not called."


def test_mcp_names_a_missing_endpoint():
    settings = _settings(mcp_tools="checkout-api=search_checkout")
    result = search_mcp(settings, "checkout-api", "timeout", 5)
    assert result == "MCP is not configured. Set MCP_URL to an https MCP endpoint."
