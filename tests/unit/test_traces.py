import json
import threading
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from incident_investigation_agent.core.config import Settings
from incident_investigation_agent.infrastructure.connectors.traces import read_trace
from incident_investigation_agent.infrastructure.file_case import CaseStore
from incident_investigation_agent.services.agent import SearchBudget, search_tools, source_lines
from incident_investigation_agent.services.gather import _jobs

_TRACE = "4f2a9c1e1b0d4a6f"
_CHECKOUT = (
    "2026-09-22T14:02:40Z checkout-api ERROR upstream payments-api status=500 "
    'body="card vault timeout" trace=4f2a9c1e1b0d4a6f'
)
_PAYMENTS = (
    "2026-09-22T14:03:02Z payments-api ERROR vault connection timed out "
    "host=vault.internal:8443 trace=4f2a9c1e1b0d4a6f"
)


def _settings(**overrides) -> Settings:
    values = dict(
        model_provider="ollama",
        ollama_host="http://127.0.0.1:11434",
        ollama_model="unused",
        bedrock_model_id="unused",
        aws_region="us-west-2",
        log_dir=Path("examples/logs"),
        case_dir=Path(".case"),
        database_url="sqlite+pysqlite://",
        app_env="local",
        trace_dir=Path("examples/traces"),
    )
    values.update(overrides)
    return Settings(**values)


def test_a_trace_id_returns_the_sample_spans():
    text = read_trace(_settings(), "checkout-api", _TRACE, 20)
    assert "span=a91c" in text
    assert "card vault timeout" in text
    assert "joins" not in text


def test_the_checkout_line_joins_the_payments_vault_span():
    text = read_trace(_settings(), "checkout-api", _CHECKOUT, 20)
    assert "joins" in text
    assert "span=a91c" in text
    assert "payments-api" in text
    assert "card vault timeout" in text
    assert "span=b22d" not in text.split("joins", 1)[1]


def test_the_payments_line_joins_its_own_vault_span():
    text = read_trace(_settings(), "payments-api", _PAYMENTS, 20)
    assert "span=c33e" in text.split("joins", 1)[1]
    assert "vault connection timed out" in text


def test_a_trace_stays_inside_the_service_directory(tmp_path: Path):
    service = tmp_path / "payments-api"
    service.mkdir()
    (service / f"{_TRACE}.txt").write_text(
        f"trace={_TRACE} span=a91c payments-api 2026-09-22T14:02:40.100Z ERROR card vault timeout\n",
        encoding="utf-8",
    )
    settings = _settings(trace_dir=tmp_path)
    assert "span=a91c" in read_trace(settings, "payments-api", _TRACE, 20)
    assert read_trace(settings, "checkout-api", _TRACE, 20) == f"No spans for trace {_TRACE} on checkout-api."


def test_a_query_without_a_trace_id_is_refused():
    text = read_trace(_settings(), "checkout-api", "../../secrets", 20)
    assert "Pass a trace id" in text


def test_production_without_a_url_names_the_setting():
    text = read_trace(_settings(app_env="prod", trace_url=""), "checkout-api", _TRACE, 20)
    assert "Set TRACE_URL" in text


def test_a_url_with_a_password_is_not_called():
    text = read_trace(
        _settings(trace_url="https://user:secret@traces.example.com"),
        "checkout-api",
        _TRACE,
        20,
    )
    assert "https" in text
    assert "secret" not in text


def test_jaeger_returns_the_span_and_hides_the_token():
    token = "trace-secret-token"
    started = int(datetime(2026, 9, 22, 14, 2, 40, 100000, tzinfo=timezone.utc).timestamp() * 1_000_000)

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path != f"/api/traces/{_TRACE}":
                self.send_response(404)
                self.end_headers()
                return
            body = json.dumps(
                {
                    "data": [
                        {
                            "traceID": _TRACE,
                            "processes": {"p1": {"serviceName": "payments-api"}},
                            "spans": [
                                {
                                    "spanID": "a91c000000000001",
                                    "operationName": f"card vault {token}",
                                    "startTime": started,
                                    "processID": "p1",
                                    "tags": [{"key": "error", "value": True}],
                                }
                            ],
                        }
                    ]
                }
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, fmt, *args):
            return

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        port = server.server_address[1]
        text = read_trace(
            _settings(trace_url=f"http://127.0.0.1:{port}", trace_token=token),
            "checkout-api",
            _CHECKOUT,
            20,
        )
    finally:
        server.shutdown()
    assert "joins" in text
    assert "span=a91c000000000001" in text
    assert "2026-09-22T14:02:40.100Z" in text
    assert "payments-api" in text
    assert token not in text
    assert "[redacted]" in text


def test_a_redirect_is_not_followed():
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(302)
            self.send_header("Location", "http://127.0.0.1:9/stolen")
            self.end_headers()

        def log_message(self, fmt, *args):
            return

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        port = server.server_address[1]
        text = read_trace(
            _settings(trace_url=f"http://127.0.0.1:{port}", trace_token="trace-secret-token"),
            "checkout-api",
            _TRACE,
            20,
        )
    finally:
        server.shutdown()
    assert "redirected" in text


def test_the_word_search_does_not_call_traces(tmp_path: Path):
    settings = _settings(connectors=("local_logs", "traces"), log_dir=tmp_path, trace_dir=tmp_path)
    labels = [job.label for job in _jobs(settings, "checkout-api", ("local_logs", "traces"), ("timeout",))]
    assert "search_logs" in labels
    assert "read_trace" not in labels


def test_the_agent_stores_the_join(tmp_path: Path):
    root = tmp_path / "traces" / "checkout-api"
    root.mkdir(parents=True)
    (root / f"{_TRACE}.txt").write_text(
        f"trace={_TRACE} span=a91c payments-api 2026-09-22T14:02:40.100Z ERROR card vault timeout\n",
        encoding="utf-8",
    )
    settings = _settings(connectors=("traces",), trace_dir=tmp_path / "traces")
    lines = source_lines(settings)
    assert any("read_trace" in line and "not a log search" in line for line in lines)
    store = CaseStore(tmp_path / "case")
    tools = search_tools(settings, store, ("checkout-api",), None, SearchBudget(4))
    found = tools[0](service="checkout-api", query=_CHECKOUT)
    assert "joins" in found
    assert "span=a91c" in found
    assert store.list()[0].kind == "timeline"
    assert store.list()[0].source == "read_trace"
