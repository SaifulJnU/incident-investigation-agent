import pytest

from incident_investigation_agent.core.config import Settings, enabled_connectors


def test_defaults_to_bedrock(monkeypatch):
    monkeypatch.delenv("MODEL_PROVIDER", raising=False)
    monkeypatch.delenv("AUTH_MODE", raising=False)
    monkeypatch.delenv("APP_ENV", raising=False)
    monkeypatch.delenv("CONNECTORS", raising=False)
    monkeypatch.setenv("OIDC_ISSUER", "https://login.example.com")
    monkeypatch.setenv("OIDC_AUDIENCE", "case-file")
    settings = Settings.from_env()
    assert settings.model_provider == "bedrock"
    assert settings.auth_mode == "oidc"
    assert settings.bedrock_model_id == "global.anthropic.claude-sonnet-4-6"
    assert settings.ollama_model == "llama3.1"
    assert enabled_connectors(settings.app_env, settings.connectors) == ("local_logs",)


def test_datadog_metric_comes_from_the_environment(monkeypatch):
    monkeypatch.setenv("AUTH_MODE", "oidc")
    monkeypatch.setenv("OIDC_ISSUER", "https://login.example.com")
    monkeypatch.setenv("DATADOG_METRIC", "sum:errors{service:SERVICE}.as_count()")
    settings = Settings.from_env()
    assert settings.datadog_metric == "sum:errors{service:SERVICE}.as_count()"


def test_service_dependencies_come_from_the_environment(monkeypatch):
    monkeypatch.setenv("AUTH_MODE", "oidc")
    monkeypatch.setenv("OIDC_ISSUER", "https://login.example.com")
    monkeypatch.setenv("SERVICE_DEPENDENCIES", "checkout-api=payments-api")
    settings = Settings.from_env()
    assert settings.service_dependencies == (("checkout-api", ("payments-api",)),)


def test_prod_uses_company_log_sources(monkeypatch):
    monkeypatch.setenv("APP_ENV", "prod")
    monkeypatch.delenv("CONNECTORS", raising=False)
    monkeypatch.setenv("AUTH_MODE", "oidc")
    monkeypatch.setenv("OIDC_ISSUER", "https://login.example.com")
    settings = Settings.from_env()
    assert enabled_connectors(settings.app_env, settings.connectors) == (
        "cloudwatch",
        "datadog",
        "loki",
        "github",
    )


def test_connectors_can_narrow_production(monkeypatch):
    monkeypatch.setenv("APP_ENV", "prod")
    monkeypatch.setenv("CONNECTORS", "cloudwatch, github")
    monkeypatch.setenv("AUTH_MODE", "oidc")
    monkeypatch.setenv("OIDC_ISSUER", "https://login.example.com")
    settings = Settings.from_env()
    assert settings.connectors == ("cloudwatch", "github")


def test_rejects_an_unknown_connector(monkeypatch):
    monkeypatch.setenv("CONNECTORS", "splunk")
    monkeypatch.setenv("AUTH_MODE", "oidc")
    monkeypatch.setenv("OIDC_ISSUER", "https://login.example.com")
    with pytest.raises(ValueError, match="Unknown connector"):
        Settings.from_env()


def test_rejects_an_unknown_app_env(monkeypatch):
    monkeypatch.setenv("APP_ENV", "staging")
    monkeypatch.setenv("AUTH_MODE", "oidc")
    monkeypatch.setenv("OIDC_ISSUER", "https://login.example.com")
    with pytest.raises(ValueError, match="APP_ENV"):
        Settings.from_env()


def test_oidc_requires_an_issuer(monkeypatch):
    monkeypatch.setenv("AUTH_MODE", "oidc")
    monkeypatch.delenv("OIDC_ISSUER", raising=False)
    with pytest.raises(ValueError, match="OIDC_ISSUER"):
        Settings.from_env()


def test_ollama_provider_and_model_override(monkeypatch):
    monkeypatch.setenv("MODEL_PROVIDER", "ollama")
    monkeypatch.setenv("OLLAMA_MODEL", "qwen2.5:7b")
    monkeypatch.setenv("OLLAMA_HOST", "http://127.0.0.1:11434")
    settings = Settings.from_env()
    assert settings.model_provider == "ollama"
    assert settings.ollama_model == "qwen2.5:7b"
    assert settings.ollama_host == "http://127.0.0.1:11434"


def test_openrouter_reads_the_key_and_free_model(monkeypatch):
    monkeypatch.setenv("MODEL_PROVIDER", "openrouter")
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-v1-local-test-key-value")
    monkeypatch.setenv("OPENROUTER_MODEL", "openrouter/free")
    settings = Settings.from_env()
    assert settings.model_provider == "openrouter"
    assert settings.openrouter_api_key == "sk-or-v1-local-test-key-value"
    assert settings.active_model() == "openrouter/free"


def test_openrouter_requires_a_key(monkeypatch):
    monkeypatch.setenv("MODEL_PROVIDER", "openrouter")
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    with pytest.raises(ValueError, match="OPENROUTER_API_KEY"):
        Settings.from_env()


def test_openai_reads_the_key_and_model(monkeypatch):
    monkeypatch.setenv("MODEL_PROVIDER", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-local-test-openai-key")
    monkeypatch.setenv("OPENAI_MODEL", "gpt-4o-mini")
    settings = Settings.from_env()
    assert settings.model_provider == "openai"
    assert settings.openai_api_key == "sk-local-test-openai-key"
    assert settings.active_model() == "gpt-4o-mini"


def test_openai_requires_a_key(monkeypatch):
    monkeypatch.setenv("MODEL_PROVIDER", "openai")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    with pytest.raises(ValueError, match="OPENAI_API_KEY"):
        Settings.from_env()


def test_openai_rejects_a_base_url_with_a_password(monkeypatch):
    monkeypatch.setenv("MODEL_PROVIDER", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-local-test-openai-key")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://user:secret@api.openai.com/v1")
    with pytest.raises(ValueError, match="OPENAI_BASE_URL"):
        Settings.from_env()


def test_rejects_unknown_provider(monkeypatch):
    monkeypatch.setenv("MODEL_PROVIDER", "anthropic")
    with pytest.raises(ValueError, match="MODEL_PROVIDER"):
        Settings.from_env()


def test_connector_timeout_defaults_and_rejects_a_wide_bound(monkeypatch):
    monkeypatch.setenv("AUTH_MODE", "oidc")
    monkeypatch.setenv("OIDC_ISSUER", "https://login.example.com")
    monkeypatch.delenv("CONNECTOR_TIMEOUT_SECONDS", raising=False)
    assert Settings.from_env().connector_timeout_seconds == 15
    monkeypatch.setenv("CONNECTOR_TIMEOUT_SECONDS", "90")
    with pytest.raises(ValueError, match="CONNECTOR_TIMEOUT_SECONDS"):
        Settings.from_env()


def test_queue_bound_defaults_and_rejects_an_unbounded_value(monkeypatch):
    monkeypatch.setenv("AUTH_MODE", "oidc")
    monkeypatch.setenv("OIDC_ISSUER", "https://login.example.com")
    monkeypatch.delenv("MAX_QUEUED_RUNS", raising=False)
    monkeypatch.delenv("MAX_QUEUED_COMPANY", raising=False)
    monkeypatch.delenv("MAX_RUNNING_RUNS", raising=False)
    monkeypatch.delenv("WORKER_BATCH", raising=False)
    monkeypatch.delenv("MAX_RELATED_SERVICES", raising=False)
    monkeypatch.delenv("MAX_CONNECTOR_CALLS", raising=False)
    settings = Settings.from_env()
    assert settings.max_queued_runs == 128
    assert settings.max_queued_company == 1000
    assert settings.max_running_runs == 16
    assert settings.worker_batch == 4
    assert settings.max_related_services == 4
    assert settings.max_connector_calls == 48
    monkeypatch.setenv("MAX_QUEUED_RUNS", "0")
    with pytest.raises(ValueError, match="MAX_QUEUED_RUNS"):
        Settings.from_env()
    monkeypatch.setenv("MAX_QUEUED_RUNS", "128")
    monkeypatch.setenv("WORKER_BATCH", "17")
    with pytest.raises(ValueError, match="WORKER_BATCH"):
        Settings.from_env()


def test_prod_refuses_the_demo_login(monkeypatch):
    monkeypatch.setenv("APP_ENV", "prod")
    monkeypatch.setenv("AUTH_MODE", "dev")
    monkeypatch.setenv("DEV_AUTH_SECRET", "local-dev-only-not-for-production-use")
    monkeypatch.setenv("DEV_USERS", "oncall|On-call engineer|checkout-api|oncall-local")
    with pytest.raises(ValueError, match="AUTH_MODE=dev"):
        Settings.from_env()


def test_local_demo_login_still_starts(monkeypatch):
    monkeypatch.setenv("APP_ENV", "local")
    monkeypatch.setenv("AUTH_MODE", "dev")
    monkeypatch.setenv("DEV_AUTH_SECRET", "local-dev-only-not-for-production-use")
    monkeypatch.setenv("DEV_USERS", "oncall|On-call engineer|checkout-api|oncall-local")
    settings = Settings.from_env()
    assert settings.auth_mode == "dev"
    assert settings.app_env == "local"
    assert settings.dev_users[0].subject == "oncall"
