"""Company-supplied service dependencies. Names are never inferred."""

from __future__ import annotations

import re

_SERVICE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,118}$")


def parse_dependencies(raw: str, *, limit: int = 4) -> tuple[tuple[str, tuple[str, ...]], ...]:
    """Read ``owner=dep|dep`` pairs. An empty string is an empty map."""
    if not raw.strip():
        return ()
    rows: list[tuple[str, tuple[str, ...]]] = []
    seen_owners: set[str] = set()
    for entry in raw.split(","):
        entry = entry.strip()
        if not entry:
            continue
        if "=" not in entry:
            raise ValueError(
                "SERVICE_DEPENDENCIES must use owner=dependency pairs, "
                "such as checkout-api=payments-api."
            )
        owner, rest = entry.split("=", 1)
        owner = owner.strip()
        if not _SERVICE.fullmatch(owner):
            raise ValueError(f"Invalid service name in SERVICE_DEPENDENCIES: {owner!r}.")
        if owner in seen_owners:
            raise ValueError(f"SERVICE_DEPENDENCIES lists {owner} more than once.")
        deps: list[str] = []
        for part in rest.split("|"):
            name = part.strip()
            if not name:
                continue
            if not _SERVICE.fullmatch(name):
                raise ValueError(f"Invalid dependency name in SERVICE_DEPENDENCIES: {name!r}.")
            if name == owner:
                continue
            if name in deps:
                continue
            deps.append(name)
            if len(deps) > limit:
                raise ValueError(
                    f"SERVICE_DEPENDENCIES can list at most {limit} dependencies for {owner}."
                )
        if not deps:
            raise ValueError(f"SERVICE_DEPENDENCIES has no dependency for {owner}.")
        seen_owners.add(owner)
        rows.append((owner, tuple(deps)))
    return tuple(rows)


def dependencies_for(
    mapping: tuple[tuple[str, tuple[str, ...]], ...],
    service: str | None,
) -> tuple[str, ...]:
    """The configured dependencies for one service. Empty when the map has none."""
    if not service:
        return ()
    for owner, deps in mapping:
        if owner == service:
            return deps
    return ()


def dependency_lines(
    mapping: tuple[tuple[str, tuple[str, ...]], ...],
    services: tuple[str, ...],
) -> tuple[str, ...]:
    """Prompt lines for services on this case. Empty when none of them are mapped."""
    lines: list[str] = []
    for name in services:
        deps = dependencies_for(mapping, name)
        if not deps:
            continue
        lines.append(f"- {name} depends on {', '.join(deps)}.")
    return tuple(lines)


def granted_dependencies(
    mapping: tuple[tuple[str, tuple[str, ...]], ...],
    may_access,
) -> dict[str, list[str]]:
    """Owners the caller may open, with dependencies they may also read."""
    out: dict[str, list[str]] = {}
    for owner, deps in mapping:
        if not may_access(owner):
            continue
        allowed = [name for name in deps if may_access(name)]
        if allowed:
            out[owner] = allowed
    return out
