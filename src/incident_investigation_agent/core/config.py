"""Runtime settings. Production defaults to Amazon Bedrock and OIDC."""

from __future__ import annotations

import os
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path

# local_logs reads LOG_DIR. Production searches the company systems below.
# http, mcp, traces, and kubernetes stay off until CONNECTORS names them. A company module can add one more.
PRODUCTION_CONNECTORS = ("cloudwatch", "datadog", "loki", "github")


def _env(name: str, default: str) -> str:
    value = os.environ.get(name)
    if value is None or not value.strip():
        return default
    return value.strip()


def _int_env(name: str, default: int, low: int, high: int) -> int:
    raw = _env(name, str(default))
    try:
        value = int(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be an integer.") from exc
    if value < low or value > high:
        raise ValueError(f"{name} must be between {low} and {high}.")
    return value


def _decimal_env(name: str, default: str, high: str) -> Decimal:
    raw = _env(name, default)
    try:
        value = Decimal(raw)
    except InvalidOperation as exc:
        raise ValueError(f"{name} must be a decimal number.") from exc
    if value < 0 or value > Decimal(high):
        raise ValueError(f"{name} must be between 0 and {high}.")
    return value


def _openai_base(raw: str, app_env: str) -> str | None:
    """An https API base. Local compose may use localhost. A password in the URL is refused."""
    import re

    text = raw.strip().rstrip("/")
    if not text:
        return None
    authority = text.split("://", 1)[-1].split("/", 1)[0]
    if "@" in authority:
        return None
    https = re.compile(
        r"^https://[A-Za-z0-9.-]+(?::[0-9]+)?(?:/[A-Za-z0-9._~:/?#\[\]@!$&'()*+,;=%-]*)?$"
    )
    local = re.compile(r"^http://(?:127\.0\.0\.1|localhost)(?::[0-9]+)?(?:/.*)?$")
    if https.fullmatch(text):
        return text
    if app_env != "prod" and local.fullmatch(text):
        return text
    return None


def parse_connectors(raw: str) -> tuple[str, ...]:
    from incident_investigation_agent.infrastructure.connectors.catalog import known_names

    known = known_names()
    names: list[str] = []
    for part in raw.split(","):
        name = part.strip().lower()
        if not name:
            continue
        if name not in known:
            listed = ", ".join(known)
            raise ValueError(f"Unknown connector {name!r}. Known connectors: {listed}.")
        if name not in names:
            names.append(name)
    return tuple(names)


def _dependencies_env(raw: str, limit: int) -> tuple[tuple[str, tuple[str, ...]], ...]:
    from incident_investigation_agent.domain.dependencies import parse_dependencies

    return parse_dependencies(raw, limit=limit)


def enabled_connectors(app_env: str, connectors: tuple[str, ...]) -> tuple[str, ...]:
    """APP_ENV=prod searches company systems. Anything else searches the log folder.

    An explicit CONNECTORS list replaces that default, so a company can turn
    systems off without changing the code.
    """
    if connectors:
        return connectors
    if app_env == "prod":
        return PRODUCTION_CONNECTORS
    return ("local_logs",)


@dataclass(frozen=True)
class DevUser:
    subject: str
    name: str
    services: frozenset[str]
    password: str

    @property
    def allows_all(self) -> bool:
        return "*" in self.services


def parse_dev_users(raw: str) -> tuple[DevUser, ...]:
    users: list[DevUser] = []
    for entry in raw.split(";"):
        entry = entry.strip()
        if not entry:
            continue
        parts = [part.strip() for part in entry.split("|")]
        if len(parts) != 4 or not parts[0] or not parts[3]:
            raise ValueError(
                "DEV_USERS entries are subject|name|services|password, "
                "separated by semicolons."
            )
        services = frozenset(item.strip() for item in parts[2].split(",") if item.strip())
        if not services:
            raise ValueError(f"DEV_USERS entry {parts[0]!r} has no services.")
        users.append(
            DevUser(
                subject=parts[0],
                name=parts[1] or parts[0],
                services=services,
                password=parts[3],
            )
        )
    return tuple(users)


@dataclass(frozen=True)
class Settings:
    model_provider: str
    ollama_host: str
    ollama_model: str
    bedrock_model_id: str
    aws_region: str
    log_dir: Path
    case_dir: Path
    database_url: str
    auth_mode: str = "oidc"
    oidc_issuer: str = ""
    oidc_audience: str = "case-file"
    oidc_jwks_url: str = ""
    oidc_client_id: str = ""
    oidc_service_claim: str = "services"
    oidc_role_claim: str = "roles"
    dev_auth_secret: str = ""
    dev_users: tuple[DevUser, ...] = ()
    app_env: str = "local"
    connectors: tuple[str, ...] = ()
    aws_endpoint_url: str = ""
    cloudwatch_log_group_prefix: str = ""
    cloudwatch_log_groups: str = ""
    cloudwatch_lookback_minutes: int = 60
    datadog_site: str = "datadoghq.com"
    datadog_api_key: str = ""
    datadog_app_key: str = ""
    datadog_service_tag: str = "service"
    datadog_metric: str = ""
    datadog_error_metric: str = ""
    datadog_lookback_minutes: int = 60
    loki_url: str = ""
    loki_token: str = ""
    loki_label: str = "service"
    loki_lookback_minutes: int = 60
    github_api_url: str = "https://api.github.com"
    github_token: str = ""
    github_org: str = ""
    github_repos: str = ""
    github_lookback_hours: int = 24
    mcp_url: str = ""
    mcp_token: str = ""
    mcp_tools: str = ""
    http_url: str = ""
    http_token: str = ""
    http_query: str = "service:{service} {query}"
    http_name: str = "HTTP"
    connector_module: str = ""
    connector_timeout_seconds: int = 15
    run_timeout_minutes: int = 20
    max_queued_runs: int = 128
    max_queued_company: int = 1000
    max_running_runs: int = 16
    worker_batch: int = 4
    max_related_services: int = 4
    service_dependencies: tuple[tuple[str, tuple[str, ...]], ...] = ()
    max_connector_calls: int = 48
    openrouter_api_key: str = ""
    openrouter_model: str = "openrouter/free"
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    openai_api_key: str = ""
    openai_model: str = "gpt-4o-mini"
    openai_base_url: str = ""
    change_dir: Path = Path("examples/changes")
    nats_url: str = ""
    trace_url: str = ""
    trace_token: str = ""
    trace_dir: Path = Path("examples/traces")
    metric_dir: Path = Path("examples/metrics")
    kubernetes_url: str = ""
    kubernetes_token: str = ""
    kubernetes_namespaces: str = ""
    k8s_dir: Path = Path("examples/k8s")
    pagerduty_intake_secret: str = ""
    pagerduty_services: str = ""
    pagerduty_severity: str = ""
    slack_intake_secret: str = ""
    slack_channels: str = ""
    slack_severity: str = ""
    model_input_per_million: Decimal = Decimal("0")
    model_output_per_million: Decimal = Decimal("0")

    @property
    def token_audience(self) -> str:
        return self.oidc_audience or "case-file"

    def active_model(self) -> str:
        if self.model_provider == "ollama":
            return self.ollama_model
        if self.model_provider == "openrouter":
            return self.openrouter_model
        if self.model_provider == "openai":
            return self.openai_model
        return self.bedrock_model_id

    @classmethod
    def from_env(cls) -> Settings:
        provider = _env("MODEL_PROVIDER", "bedrock").lower()
        if provider not in {"bedrock", "ollama", "openrouter", "openai"}:
            raise ValueError(
                "MODEL_PROVIDER must be 'bedrock', 'ollama', 'openrouter', or 'openai', "
                f"got {provider!r}"
            )
        openrouter_key = _env("OPENROUTER_API_KEY", "")
        if provider == "openrouter" and not openrouter_key:
            raise ValueError(
                "OPENROUTER_API_KEY is required when MODEL_PROVIDER=openrouter."
            )
        openai_key = _env("OPENAI_API_KEY", "")
        if provider == "openai" and not openai_key:
            raise ValueError("OPENAI_API_KEY is required when MODEL_PROVIDER=openai.")
        openai_base = _env("OPENAI_BASE_URL", "").rstrip("/")
        if provider == "openai" and openai_base:
            if _openai_base(openai_base, _env("APP_ENV", "local").lower()) is None:
                raise ValueError("OPENAI_BASE_URL must be https, so it was not used.")
        auth_mode = _env("AUTH_MODE", "oidc").lower()
        if auth_mode not in {"oidc", "dev"}:
            raise ValueError("AUTH_MODE must be 'oidc' or 'dev', " f"got {auth_mode!r}")
        app_env = _env("APP_ENV", "local").lower()
        if app_env not in {"local", "prod"}:
            raise ValueError("APP_ENV must be 'local' or 'prod', " f"got {app_env!r}")
        if app_env == "prod" and auth_mode == "dev":
            raise ValueError(
                "AUTH_MODE=dev is only for the local demo. "
                "APP_ENV=prod requires AUTH_MODE=oidc."
            )
        module = _env("CONNECTOR_MODULE", "")
        if module:
            from incident_investigation_agent.infrastructure.connectors.catalog import (
                load_connector_module,
            )

            load_connector_module(module)
        from incident_investigation_agent.infrastructure.connectors.http_api import clean_http_name

        http_name = clean_http_name(_env("HTTP_NAME", "HTTP"))
        connectors = parse_connectors(_env("CONNECTORS", ""))
        issuer = _env("OIDC_ISSUER", "")
        audience = _env("OIDC_AUDIENCE", "case-file")
        secret = _env("DEV_AUTH_SECRET", "")
        users = parse_dev_users(_env("DEV_USERS", ""))
        if auth_mode == "oidc" and not issuer:
            raise ValueError("OIDC_ISSUER is required when AUTH_MODE=oidc.")
        if auth_mode == "dev":
            if len(secret) < 16:
                raise ValueError(
                    "DEV_AUTH_SECRET must be at least 16 characters when AUTH_MODE=dev."
                )
            if not users:
                raise ValueError("DEV_USERS is required when AUTH_MODE=dev.")
        max_related = _int_env("MAX_RELATED_SERVICES", 4, 1, 8)
        return cls(
            model_provider=provider,
            ollama_host=_env("OLLAMA_HOST", "http://localhost:11434"),
            ollama_model=_env("OLLAMA_MODEL", "llama3.1"),
            bedrock_model_id=_env(
                "BEDROCK_MODEL_ID", "global.anthropic.claude-sonnet-4-6"
            ),
            openrouter_api_key=openrouter_key,
            openrouter_model=_env("OPENROUTER_MODEL", "openrouter/free"),
            openrouter_base_url=_env(
                "OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1"
            ).rstrip("/"),
            openai_api_key=openai_key,
            openai_model=_env("OPENAI_MODEL", "gpt-4o-mini"),
            openai_base_url=openai_base,
            aws_region=_env("AWS_REGION", "us-west-2"),
            aws_endpoint_url=_env("AWS_ENDPOINT_URL", ""),
            log_dir=Path(_env("LOG_DIR", "examples/logs")),
            change_dir=Path(_env("CHANGE_DIR", str(Path(_env("LOG_DIR", "examples/logs")).parent / "changes"))),
            case_dir=Path(_env("CASE_DIR", ".case")),
            database_url=_env(
                "DATABASE_URL",
                "postgresql+psycopg://investigator:investigator@localhost:5432/investigations",
            ),
            auth_mode=auth_mode,
            oidc_issuer=issuer,
            oidc_audience=audience,
            oidc_jwks_url=_env("OIDC_JWKS_URL", ""),
            oidc_client_id=_env("OIDC_CLIENT_ID", ""),
            oidc_service_claim=_env("OIDC_SERVICE_CLAIM", "services"),
            oidc_role_claim=_env("OIDC_ROLE_CLAIM", "roles"),
            dev_auth_secret=secret,
            dev_users=users,
            app_env=app_env,
            connectors=connectors,
            cloudwatch_log_group_prefix=_env("CLOUDWATCH_LOG_GROUP_PREFIX", ""),
            cloudwatch_log_groups=_env("CLOUDWATCH_LOG_GROUPS", ""),
            cloudwatch_lookback_minutes=_int_env(
                "CLOUDWATCH_LOOKBACK_MINUTES", 60, 1, 1440
            ),
            datadog_site=_env("DATADOG_SITE", "datadoghq.com"),
            datadog_api_key=_env("DATADOG_API_KEY", ""),
            datadog_app_key=_env("DATADOG_APP_KEY", ""),
            datadog_service_tag=_env("DATADOG_SERVICE_TAG", "service"),
            datadog_metric=_env("DATADOG_METRIC", ""),
            datadog_error_metric=_env("DATADOG_ERROR_METRIC", ""),
            datadog_lookback_minutes=_int_env("DATADOG_LOOKBACK_MINUTES", 60, 1, 1440),
            loki_url=_env("LOKI_URL", ""),
            loki_token=_env("LOKI_TOKEN", ""),
            loki_label=_env("LOKI_LABEL", "service"),
            loki_lookback_minutes=_int_env("LOKI_LOOKBACK_MINUTES", 60, 1, 1440),
            github_api_url=_env("GITHUB_API_URL", "https://api.github.com").rstrip("/"),
            github_token=_env("GITHUB_TOKEN", ""),
            github_org=_env("GITHUB_ORG", ""),
            github_repos=_env("GITHUB_REPOS", ""),
            github_lookback_hours=_int_env("GITHUB_LOOKBACK_HOURS", 24, 1, 168),
            mcp_url=_env("MCP_URL", "").rstrip("/"),
            mcp_token=_env("MCP_TOKEN", ""),
            mcp_tools=_env("MCP_TOOLS", ""),
            http_url=_env("HTTP_URL", "").rstrip("/"),
            http_token=_env("HTTP_TOKEN", ""),
            http_query=_env("HTTP_QUERY", "service:{service} {query}"),
            http_name=http_name,
            connector_module=module,
            connector_timeout_seconds=_int_env("CONNECTOR_TIMEOUT_SECONDS", 15, 1, 60),
            run_timeout_minutes=_int_env("RUN_TIMEOUT_MINUTES", 20, 1, 240),
            max_queued_runs=_int_env("MAX_QUEUED_RUNS", 128, 1, 500),
            max_queued_company=_int_env("MAX_QUEUED_COMPANY", 1000, 1, 10000),
            max_running_runs=_int_env("MAX_RUNNING_RUNS", 16, 1, 500),
            worker_batch=_int_env("WORKER_BATCH", 4, 1, 16),
            max_related_services=max_related,
            service_dependencies=_dependencies_env(
                _env("SERVICE_DEPENDENCIES", ""),
                max_related,
            ),
            max_connector_calls=_int_env("MAX_CONNECTOR_CALLS", 48, 1, 400),
            nats_url=_env("NATS_URL", ""),
            trace_url=_env("TRACE_URL", "").rstrip("/"),
            trace_token=_env("TRACE_TOKEN", ""),
            trace_dir=Path(
                _env(
                    "TRACE_DIR",
                    str(Path(_env("LOG_DIR", "examples/logs")).parent / "traces"),
                )
            ),
            metric_dir=Path(
                _env(
                    "METRIC_DIR",
                    str(Path(_env("LOG_DIR", "examples/logs")).parent / "metrics"),
                )
            ),
            kubernetes_url=_env("KUBERNETES_URL", "").rstrip("/"),
            kubernetes_token=_env("KUBERNETES_TOKEN", ""),
            kubernetes_namespaces=_env("KUBERNETES_NAMESPACES", ""),
            k8s_dir=Path(
                _env(
                    "K8S_DIR",
                    str(Path(_env("LOG_DIR", "examples/logs")).parent / "k8s"),
                )
            ),
            pagerduty_intake_secret=_env("PAGERDUTY_INTAKE_SECRET", ""),
            pagerduty_services=_env("PAGERDUTY_SERVICES", ""),
            pagerduty_severity=_env("PAGERDUTY_SEVERITY", ""),
            slack_intake_secret=_env("SLACK_INTAKE_SECRET", ""),
            slack_channels=_env("SLACK_CHANNELS", ""),
            slack_severity=_env("SLACK_SEVERITY", ""),
            model_input_per_million=_decimal_env("MODEL_INPUT_PER_MILLION", "0", "100000"),
            model_output_per_million=_decimal_env("MODEL_OUTPUT_PER_MILLION", "0", "100000"),
        )
