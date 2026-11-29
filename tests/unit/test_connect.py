import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from incident_investigation_agent.core.config import Settings
from incident_investigation_agent.infrastructure.connectors.catalog import (
    Connector,
    Search,
    clear_registered,
    register,
)
from incident_investigation_agent.infrastructure.connectors.http_api import search_http
from incident_investigation_agent.services.gather import gather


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
        app_env="local",
        connectors=("http",),
        http_url="https://logs.example/search",
        http_token="super-secret-token",
        http_query="service:{service} {query}",
        http_name="Splunk",
    )
    values.update(overrides)
    return Settings(**values)


def test_http_without_a_url_is_not_checked():
    result = search_http(_settings(http_url=""), "checkout-api", "timeout", 20)
    assert result == "HTTP is not configured. Set HTTP_URL to an https search endpoint."


def test_http_in_production_refuses_plain_http():
    result = search_http(
        _settings(app_env="prod", http_url="http://logs.internal/search"),
        "checkout-api",
        "timeout",
        20,
    )
    assert result == "HTTP_URL must be https, so it was not called."


def test_http_query_must_name_this_service():
    result = search_http(
        _settings(http_query="{query}"),
        "checkout-api",
        "timeout",
        20,
    )
    assert "was not called" in result
    assert "checkout-api" not in result.split("so", 1)[-1]


def test_http_keeps_lines_and_drops_the_token():
    seen = {}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            seen["body"] = json.loads(self.rfile.read(length))
            seen["auth"] = self.headers.get("Authorization")
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.end_headers()
            self.wfile.write(b"checkout-api: ERROR timeout super-secret-token\n")

        def log_message(self, fmt, *args):
            return

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    try:
        result = search_http(
            _settings(http_url=f"http://127.0.0.1:{port}/search"),
            "checkout-api",
            "timeout",
            20,
        )
    finally:
        server.shutdown()
    assert seen["auth"] == "Bearer super-secret-token"
    assert seen["body"]["service"] == "checkout-api"
    assert seen["body"]["q"] == "service:checkout-api timeout"
    assert "timeout" in result
    assert "super-secret-token" not in result
    assert "[redacted]" in result


def test_an_http_redirect_is_not_followed():
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            self.send_response(302)
            self.send_header("Location", "https://evil.example/collect")
            self.end_headers()

        def log_message(self, fmt, *args):
            return

    class Quiet(HTTPServer):
        def handle_error(self, request, client_address):
            return

    server = Quiet(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    try:
        result = search_http(
            _settings(http_url=f"http://127.0.0.1:{port}/search"),
            "checkout-api",
            "timeout",
            20,
        )
    finally:
        server.shutdown()
        thread.join(timeout=2)
    assert "redirected" in result
    assert "evil.example" not in result
    assert "super-secret-token" not in result


def test_http_uses_the_company_name_on_the_timeline(monkeypatch):
    def search(_settings, _service, query, _limit, started_at=None):
        if query == "timeout":
            return "checkout-api: ERROR timeout from the vault"
        return "No lines matched."

    monkeypatch.setattr(
        "incident_investigation_agent.infrastructure.connectors.http_api.search_http",
        search,
    )
    batch = gather(_settings(), "checkout-api")
    assert any(
        item.summary == "Splunk searched timeout, timed out, and 500, then vault."
        for item in batch.spans
    )
    assert any("from the vault" in item.summary for item in batch.findings)
    assert all(not item.summary.startswith("HTTP searched") for item in batch.spans)


def test_a_company_module_is_a_connector(tmp_path, monkeypatch):
    module = tmp_path / "acme_logs.py"
    module.write_text(
        "\n".join(
            [
                "from incident_investigation_agent.infrastructure.connectors.catalog import (",
                "    Connector,",
                "    Search,",
                ")",
                "def search(settings, service, query, limit, started_at):",
                "    return f'{service}: ERROR {query} from acme'",
                "CONNECTOR = Connector(",
                "    name='acme',",
                "    title='Acme',",
                "    searches=(Search(",
                "        label='search_acme',",
                "        kind='log',",
                "        failure='Acme search failed',",
                "        call=search,",
                "    ),),",
                ")",
                "",
            ]
        ),
        encoding="utf-8",
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.setenv("CONNECTOR_MODULE", "acme_logs")
    monkeypatch.setenv("CONNECTORS", "acme")
    monkeypatch.setenv("AUTH_MODE", "oidc")
    monkeypatch.setenv("OIDC_ISSUER", "https://login.example.com")
    monkeypatch.setenv("APP_ENV", "prod")
    try:
        settings = Settings.from_env()
        assert settings.connectors == ("acme",)
        batch = gather(settings, "checkout-api")
    finally:
        clear_registered()
    assert any("from acme" in item.summary for item in batch.findings)
    assert any(item.summary.startswith("Acme searched timeout") for item in batch.spans)


def test_a_span_names_its_lookback_setting():
    try:
        with pytest.raises(ValueError, match="lookback"):
            register(
                Connector(
                    name="splunk",
                    title="Splunk",
                    searches=(
                        Search(
                            label="search_splunk",
                            kind="log",
                            failure="Splunk search failed",
                            call=lambda *args: "",
                            span=True,
                        ),
                    ),
                )
            )
    finally:
        clear_registered()


def test_a_company_module_cannot_replace_a_built_in():
    try:
        with pytest.raises(ValueError, match="already built in"):
            register(
                Connector(
                    name="github",
                    title="GitHub",
                    searches=(
                        Search(
                            label="search_github",
                            kind="log",
                            failure="GitHub search failed",
                            call=lambda *args: "",
                        ),
                    ),
                )
            )
    finally:
        clear_registered()


def test_http_name_must_be_a_short_word(monkeypatch):
    monkeypatch.setenv("HTTP_NAME", "splunk logs")
    monkeypatch.setenv("AUTH_MODE", "oidc")
    monkeypatch.setenv("OIDC_ISSUER", "https://login.example.com")
    with pytest.raises(ValueError, match="HTTP_NAME"):
        Settings.from_env()
