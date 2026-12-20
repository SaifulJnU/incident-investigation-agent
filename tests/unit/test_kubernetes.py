"""Kubernetes reads stay read-only and stay on the case service."""

from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread

from incident_investigation_agent.core.config import Settings
from incident_investigation_agent.infrastructure.connectors.kubernetes import read_kubernetes_events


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
        k8s_dir=Path("examples/k8s"),
    )
    values.update(overrides)
    return Settings(**values)


def test_the_payments_sample_repeats_the_deploy_line():
    log = Path("examples/logs/payments-api/api.log").read_text(encoding="utf-8")
    events = Path("examples/k8s/payments-api/events.txt").read_text(encoding="utf-8")
    assert "2026-09-22T14:02:11Z payments-api INFO deploy version=1.42.0" in log
    assert events.strip() == "2026-09-22T14:02:11Z payments-api deploy version=1.42.0"
    text = read_kubernetes_events(_settings(), "payments-api")
    assert text == events.strip()
    assert "CrashLoop" not in text
    assert read_kubernetes_events(_settings(), "checkout-api") == (
        "No Kubernetes events for checkout-api."
    )


def test_a_checkout_case_cannot_read_the_payments_file(tmp_path: Path):
    payments = tmp_path / "payments-api"
    payments.mkdir()
    (payments / "events.txt").write_text(
        "2026-09-22T14:02:11Z payments-api deploy version=1.42.0\n",
        encoding="utf-8",
    )
    checkout = tmp_path / "checkout-api"
    checkout.mkdir()
    (checkout / "events.txt").write_text(
        "2026-09-22T14:03:15Z checkout-api ERROR status=500\n",
        encoding="utf-8",
    )
    settings = _settings(k8s_dir=tmp_path)
    text = read_kubernetes_events(settings, "checkout-api")
    assert "payments-api" not in text
    assert "checkout-api ERROR status=500" in text


def test_production_without_a_url_names_the_setting():
    text = read_kubernetes_events(
        _settings(app_env="prod", kubernetes_url=""),
        "checkout-api",
    )
    assert "Set KUBERNETES_URL" in text


def test_a_url_with_a_password_is_not_called():
    text = read_kubernetes_events(
        _settings(kubernetes_url="https://user:secret@kube.example.com"),
        "checkout-api",
    )
    assert "https" in text
    assert "secret" not in text


def test_the_api_returns_events_and_pods_without_env():
    token = "kube-secret-token"

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.headers.get("Authorization") != f"Bearer {token}":
                self.send_response(401)
                self.end_headers()
                return
            if self.path.endswith("/events"):
                body = {
                    "items": [
                        {
                            "lastTimestamp": "2026-09-22T14:02:11Z",
                            "reason": "ScalingReplicaSet",
                            "message": "Scaled up replica set payments-api",
                            "involvedObject": {"kind": "Deployment", "name": "payments-api"},
                        }
                    ]
                }
            elif self.path.endswith("/pods"):
                body = {
                    "items": [
                        {
                            "metadata": {"name": "payments-api-1"},
                            "spec": {"containers": [{"env": [{"name": "TOKEN", "value": token}]}]},
                            "status": {
                                "phase": "Running",
                                "containerStatuses": [{"restartCount": 0}],
                            },
                        }
                    ]
                }
            else:
                self.send_response(404)
                self.end_headers()
                return
            raw = json.dumps(body).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, *_args):
            return

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        host, port = server.server_address
        text = read_kubernetes_events(
            _settings(
                kubernetes_url=f"http://{host}:{port}",
                kubernetes_token=token,
            ),
            "payments-api",
        )
    finally:
        server.shutdown()
        server.server_close()

    assert "ScalingReplicaSet" in text
    assert "payments-api pod payments-api-1 phase=Running restarts=0" in text
    assert token not in text
    assert "TOKEN" not in text
    assert "spec" not in text
