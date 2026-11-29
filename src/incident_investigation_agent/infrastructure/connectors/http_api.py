"""POST one search to an https endpoint the company already runs. Does not write back."""

from __future__ import annotations

import re

from strands import tool

from incident_investigation_agent.core.config import Settings
from incident_investigation_agent.infrastructure.connectors.http import ConnectorError, request_text
from incident_investigation_agent.infrastructure.connectors.mapping import clean_query, require_service
from incident_investigation_agent.infrastructure.redact import configured_secrets, redact

_HTTPS = re.compile(
    r"^https://[A-Za-z0-9.-]+(?::[0-9]+)?(?:/[A-Za-z0-9._~:/?#\[\]@!$&'()*+,;=%-]*)?$"
)
_LOCAL = re.compile(r"^http://(?:127\.0\.0\.1|localhost)(?::[0-9]+)?(?:/.*)?$")
_NAME = re.compile(r"[A-Za-z][A-Za-z0-9-]{0,30}")


def clean_http_name(name: str) -> str:
    text = name.strip() or "HTTP"
    if not _NAME.fullmatch(text):
        raise ValueError("HTTP_NAME must be a short word such as Splunk.")
    return text


def tools_for(settings: Settings, service: str | None):
    @tool
    def search_http_tool(query: str, limit: int = 20) -> str:
        """Search this company's HTTP endpoint for this case. Read-only.

        Args:
            query: A short word to send
            limit: Maximum lines to keep
        """
        return search_http(settings, service, query, limit)

    return [search_http_tool]


def search_http(
    settings: Settings,
    service: str | None,
    query: str,
    limit: int,
    started_at=None,
) -> str:
    """POST the query. The template has to name this case's service."""
    del started_at
    scoped = require_service(service)
    if scoped is None:
        return "No service is set on this case, so HTTP was not searched."
    needle = clean_query(query)
    if needle is None:
        return "Query is empty or has characters HTTP search does not send."
    url = _url(settings.http_url, settings.app_env)
    if url is None:
        if not settings.http_url.strip():
            return "HTTP is not configured. Set HTTP_URL to an https search endpoint."
        return "HTTP_URL must be https, so it was not called."
    template = settings.http_query.strip() or "service:{service} {query}"
    if "{service}" not in template or "{query}" not in template:
        return "HTTP_QUERY must include {service} and {query}, so it was not called."
    rendered = template.replace("{service}", scoped).replace("{query}", needle)
    if scoped not in rendered:
        return "HTTP query does not name this service, so it was not called."
    secrets = configured_secrets(settings)
    headers = {}
    if settings.http_token:
        headers["Authorization"] = f"Bearer {settings.http_token}"
    capped = _limit(limit)
    try:
        body = request_text(
            url,
            headers=headers,
            payload={"service": scoped, "query": needle, "q": rendered, "limit": capped},
            timeout=settings.connector_timeout_seconds,
        )
    except ConnectorError as exc:
        return f"HTTP search failed: {exc}"
    lines = [line.strip() for line in redact(body, secrets).splitlines() if line.strip()]
    if not lines:
        return f"No lines matched {needle!r}."
    return "\n".join(lines[:capped])


def _url(raw: str, app_env: str) -> str | None:
    text = raw.strip().rstrip("/")
    if not text or "@" in text.split("://", 1)[-1].split("/", 1)[0]:
        return None
    if _HTTPS.fullmatch(text):
        return text
    if app_env != "prod" and _LOCAL.fullmatch(text):
        return text
    return None


def _limit(limit: int) -> int:
    if limit < 1:
        return 1
    return min(limit, 20)
