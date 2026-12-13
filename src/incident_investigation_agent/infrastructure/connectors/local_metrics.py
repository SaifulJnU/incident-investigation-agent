"""Read one local metric file. Does not call Datadog and does not invent a point."""

from __future__ import annotations

import re
from datetime import datetime

from strands import tool

from incident_investigation_agent.core.config import Settings
from incident_investigation_agent.infrastructure.connectors.mapping import require_service
from incident_investigation_agent.infrastructure.logs import scoped_log_dir

_LINE = re.compile(
    r"^(?P<stamp>\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z) "
    r"(?P<name>[A-Za-z][A-Za-z0-9_]{0,40}) "
    r"(?P<value>-?\d+(?:\.\d+)?)$"
)
_SERIES_LIMIT = 3
_POINT_LIMIT = 20


def tools_for(settings: Settings, service: str | None):
    @tool(name="query_local_latency")
    def read_latency() -> str:
        """Read the local latency series for this case's service. Read-only."""
        return query_local_latency(settings, service)

    @tool(name="query_local_error_rate")
    def read_error_rate() -> str:
        """Read the local error-rate series for this case's service. Read-only."""
        return query_local_error_rate(settings, service)

    return [read_latency, read_error_rate]


def query_local_metric(
    settings: Settings,
    service: str | None,
    *,
    started_at: datetime | None = None,
) -> str:
    """Last and peak for every series in the file. A missing file is not a zero."""
    return _read(settings, service, started_at, lambda _name: True, "No local metric points")


def query_local_latency(
    settings: Settings,
    service: str | None,
    *,
    started_at: datetime | None = None,
) -> str:
    """Last and peak for latency series only."""
    return _read(
        settings,
        service,
        started_at,
        lambda name: name == "latency_ms" or name.startswith("latency_"),
        "No latency points",
    )


def query_local_error_rate(
    settings: Settings,
    service: str | None,
    *,
    started_at: datetime | None = None,
) -> str:
    """Last and peak for an error_rate series. A missing series is not invented."""
    return _read(
        settings,
        service,
        started_at,
        lambda name: name == "error_rate",
        "No error_rate points",
    )


def _read(
    settings: Settings,
    service: str | None,
    started_at: datetime | None,
    wanted,
    empty: str,
) -> str:
    del started_at
    scoped = require_service(service)
    if scoped is None:
        return "No service is set on this case, so the local metric was not read."
    try:
        path = scoped_log_dir(settings.metric_dir, scoped) / "metric.txt"
    except ValueError:
        return f"Invalid service name {service!r}. The local metric was not read."
    if not path.is_file():
        return f"No local metric for {scoped}."
    series, omitted = _series(path.read_text(encoding="utf-8"), wanted)
    if not series:
        return f"{empty} for {scoped}."
    lines: list[str] = []
    for name, points in series:
        last = points[-1][1]
        peak = max(value for _stamp, value in points)
        for index, (stamp, value) in enumerate(points):
            line = f"{stamp} local metric {scoped} {name}={_number(value)}"
            if index == len(points) - 1:
                line += f" last={_number(last)} peak={_number(peak)}"
            lines.append(line)
    if omitted:
        lines.append(f"One more series for {scoped} was left off.")
    return "\n".join(lines)


def _series(text: str, wanted) -> tuple[list[tuple[str, list[tuple[str, float]]]], bool]:
    grouped: dict[str, list[tuple[str, float]]] = {}
    omitted = False
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        match = _LINE.fullmatch(line)
        if match is None:
            continue
        number = _count(match.group("value"))
        if number is None:
            continue
        name = match.group("name")
        if not wanted(name):
            continue
        if name not in grouped and len(grouped) == _SERIES_LIMIT:
            omitted = True
            continue
        points = grouped.setdefault(name, [])
        if len(points) == _POINT_LIMIT:
            continue
        points.append((match.group("stamp"), number))
    ordered = []
    for name, points in grouped.items():
        ordered.append((name, sorted(points, key=lambda item: item[0])))
    return ordered, omitted


def _count(value: str) -> float | None:
    try:
        number = float(value)
    except ValueError:
        return None
    if number != number or number in (float("inf"), float("-inf")):
        return None
    return number


def _number(value: float) -> str:
    rounded = round(value, 4)
    if rounded == int(rounded):
        return str(int(rounded))
    return f"{rounded:.4f}".rstrip("0").rstrip(".")
