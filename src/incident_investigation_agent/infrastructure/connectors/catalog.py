"""The connector list. Gather reads this. It does not keep a second map.

A built-in system is turned on with CONNECTORS. A company adds one more by
setting CONNECTOR_MODULE to a module that defines CONNECTOR. That module is
code in the company image, not a value from a case.
"""

from __future__ import annotations

import importlib
import re
from collections.abc import Callable
from dataclasses import dataclass

from incident_investigation_agent.core.config import Settings

_NAME = re.compile(r"[a-z][a-z0-9_]{0,30}")
_LABEL = re.compile(r"[a-z][a-z0-9_]{0,40}")
_MODULE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*")
_HTTP_NAME = re.compile(r"[A-Za-z][A-Za-z0-9-]{0,30}")


@dataclass(frozen=True)
class Search:
    """One read-only call. It returns text. It does not write to the other system."""

    label: str
    kind: str
    failure: str
    call: Callable[..., str]
    repeats: bool = True
    words: bool = True
    span: bool = False
    span_attr: str = ""
    span_unit: str = "minutes"
    title_attr: str = ""


@dataclass(frozen=True)
class Connector:
    """A system a company can turn on by name."""

    name: str
    title: str
    searches: tuple[Search, ...]
    tools_for: Callable | None = None


_EXTRA: list[Connector] = []


def _word(module: str, function: str, timed: bool):
    def call(settings, service, query, limit, started_at):
        target = getattr(_load(module), function)
        if timed:
            return target(settings, service, query, limit, started_at)
        return target(settings, service, query, limit)

    return call


def _once(module: str, function: str):
    def call(settings, service, query, limit, started_at):
        del query, limit
        target = getattr(_load(module), function)
        return target(settings, service, started_at=started_at)

    return call


def _tools(module: str):
    def tools_for(settings, service):
        return _load(module).tools_for(settings, service)

    return tools_for


def _load(module: str):
    return importlib.import_module(
        f"incident_investigation_agent.infrastructure.connectors.{module}"
    )


def _builtins() -> tuple[Connector, ...]:
    return (
        Connector(
            "local_logs",
            "Local logs",
            (
                Search(
                    "search_logs",
                    "log",
                    "Log search failed",
                    _word("local_logs", "search_local_logs", timed=False),
                ),
            ),
            _tools("local_logs"),
        ),
        Connector(
            "local_metrics",
            "Local metrics",
            (
                Search(
                    "query_local_latency",
                    "symptom",
                    "Local latency read failed",
                    _once("local_metrics", "query_local_latency"),
                    repeats=False,
                    words=False,
                ),
                Search(
                    "query_local_error_rate",
                    "symptom",
                    "Local error rate read failed",
                    _once("local_metrics", "query_local_error_rate"),
                    repeats=False,
                    words=False,
                ),
            ),
            _tools("local_metrics"),
        ),
        Connector(
            "cloudwatch",
            "CloudWatch",
            (
                Search(
                    "search_cloudwatch",
                    "log",
                    "CloudWatch search failed",
                    _word("cloudwatch", "search_cloudwatch_logs", timed=True),
                    span=True,
                    span_attr="cloudwatch_lookback_minutes",
                ),
            ),
            _tools("cloudwatch"),
        ),
        Connector(
            "datadog",
            "Datadog",
            (
                Search(
                    "search_datadog",
                    "log",
                    "Datadog search failed",
                    _word("datadog", "search_datadog_logs", timed=True),
                    span=True,
                    span_attr="datadog_lookback_minutes",
                ),
                Search(
                    "query_datadog_metric",
                    "symptom",
                    "Datadog metric query failed",
                    _once("datadog", "query_datadog_metric"),
                    repeats=False,
                    words=False,
                    span=True,
                    span_attr="datadog_lookback_minutes",
                ),
                Search(
                    "query_datadog_error_rate",
                    "symptom",
                    "Datadog error rate query failed",
                    _once("datadog", "query_datadog_error_rate"),
                    repeats=False,
                    words=False,
                ),
            ),
            _tools("datadog"),
        ),
        Connector(
            "loki",
            "Loki",
            (
                Search(
                    "search_loki",
                    "log",
                    "Loki search failed",
                    _word("loki", "search_loki_logs", timed=True),
                    span=True,
                    span_attr="loki_lookback_minutes",
                ),
            ),
            _tools("loki"),
        ),
        Connector(
            "github",
            "GitHub",
            (
                Search(
                    "list_recent_commits",
                    "change",
                    "Commit list failed",
                    _once("github", "list_commits"),
                    repeats=False,
                    words=False,
                    span=True,
                    span_attr="github_lookback_hours",
                    span_unit="hours",
                ),
                Search(
                    "read_pull_request",
                    "change",
                    "Pull request read failed",
                    _word("github", "read_pull", timed=False),
                    words=False,
                ),
                Search(
                    "read_commit_diff",
                    "change",
                    "Commit diff failed",
                    _word("github", "read_commit", timed=False),
                    words=False,
                ),
            ),
            _tools("github"),
        ),
        Connector(
            "kubernetes",
            "Kubernetes",
            (
                Search(
                    "read_kubernetes_events",
                    "change",
                    "Kubernetes read failed",
                    _once("kubernetes", "read_kubernetes_events"),
                    repeats=False,
                    words=False,
                ),
            ),
            _tools("kubernetes"),
        ),
        Connector(
            "traces",
            "Traces",
            (
                Search(
                    "read_trace",
                    "timeline",
                    "Trace read failed",
                    _word("traces", "read_trace", timed=False),
                    words=False,
                ),
            ),
            _tools("traces"),
        ),
        Connector(
            "mcp",
            "MCP",
            (
                Search(
                    "search_mcp",
                    "log",
                    "MCP search failed",
                    _word("mcp", "search_mcp", timed=False),
                ),
            ),
            _tools("mcp"),
        ),
        Connector(
            "http",
            "HTTP",
            (
                Search(
                    "search_http",
                    "log",
                    "HTTP search failed",
                    _word("http_api", "search_http", timed=False),
                    title_attr="http_name",
                ),
            ),
            _tools("http_api"),
        ),
    )


_BUILTINS = _builtins()


def register(connector: Connector) -> None:
    """Add a company connector. A built-in name cannot be replaced."""
    if not _NAME.fullmatch(connector.name):
        raise ValueError("A connector name is a short word, such as splunk.")
    for search in connector.searches:
        if not _LABEL.fullmatch(search.label):
            raise ValueError("A search label is one word, such as search_splunk.")
        if search.kind not in {"log", "change", "symptom", "timeline", "hypothesis"}:
            raise ValueError("A search kind is log, change, symptom, timeline, or hypothesis.")
        if search.span and not search.span_attr:
            raise ValueError(
                "A search with a span names the lookback setting, such as cloudwatch_lookback_minutes."
            )
    if connector.name in {item.name for item in _BUILTINS}:
        raise ValueError(f"Connector {connector.name!r} is already built in.")
    for item in _EXTRA:
        if item.name == connector.name:
            return
    _EXTRA.append(connector)


def clear_registered() -> None:
    """Drop company connectors. Tests use this so one case does not leak into the next."""
    _EXTRA.clear()


def load_connector_module(dotted: str) -> None:
    """Import a company module and register its CONNECTOR."""
    if not _MODULE.fullmatch(dotted):
        raise ValueError(
            "CONNECTOR_MODULE must be a Python module name, such as company.splunk."
        )
    try:
        module = importlib.import_module(dotted)
    except Exception as exc:
        raise ValueError(
            f"Could not load CONNECTOR_MODULE {dotted!r}: {exc.__class__.__name__}."
        ) from exc
    connector = getattr(module, "CONNECTOR", None)
    if not isinstance(connector, Connector):
        raise ValueError(f"{dotted} must define CONNECTOR.")
    register(connector)


def all_connectors() -> tuple[Connector, ...]:
    return (*_BUILTINS, *_EXTRA)


def known_names() -> tuple[str, ...]:
    return tuple(item.name for item in all_connectors())


def ordered(names: tuple[str, ...]) -> tuple[Connector, ...]:
    """The connectors named here, in that order."""
    found = {item.name: item for item in all_connectors()}
    missing = [name for name in names if name not in found]
    if missing:
        known = ", ".join(known_names())
        raise ValueError(f"Unknown connector {missing[0]!r}. Known connectors: {known}.")
    return tuple(found[name] for name in names)


def span_order(names: tuple[str, ...]) -> tuple[Connector, ...]:
    """Time-bounded connectors in catalog order, so the timeline does not jump around."""
    wanted = set(names)
    return tuple(item for item in all_connectors() if item.name in wanted)


def word_labels() -> frozenset[str]:
    labels = [
        search.label
        for connector in all_connectors()
        for search in connector.searches
        if search.words
    ]
    return frozenset(labels)


def word_titles(settings: Settings) -> dict[str, str]:
    """The timeline name for each word search. HTTP uses HTTP_NAME when it is a short word."""
    titles = {}
    for connector in all_connectors():
        for search in connector.searches:
            if search.words:
                titles[search.label] = _title(connector, search, settings)
    return titles


def _title(connector: Connector, search: Search, settings: Settings) -> str:
    if search.title_attr:
        raw = str(getattr(settings, search.title_attr, "") or "").strip()
        if _HTTP_NAME.fullmatch(raw):
            return raw
    return connector.title
