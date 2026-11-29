"""Turn APP_ENV and CONNECTORS into the tool list for one investigation."""

from __future__ import annotations

from incident_investigation_agent.core.config import Settings, enabled_connectors
from incident_investigation_agent.infrastructure.connectors.catalog import ordered


def connector_tools(settings: Settings, service: str | None):
    tools = []
    names = enabled_connectors(settings.app_env, settings.connectors)
    for connector in ordered(names):
        if connector.tools_for is None:
            continue
        tools.extend(connector.tools_for(settings, service))
    return tools
