"""List recent commits for the case service. Does not create or change anything on GitHub."""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urlencode

from strands import tool

from incident_investigation_agent.core.config import Settings
from incident_investigation_agent.infrastructure.connectors.http import (
    ConnectorError,
    RateLimited,
    request_json,
)
from incident_investigation_agent.infrastructure.connectors.mapping import mapped_target, require_service
from incident_investigation_agent.infrastructure.connectors.window import during, search_span, stamp

_REPO = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_API = re.compile(r"^https://[A-Za-z0-9.-]+(?::[0-9]+)?(?:/api/v3)?$")


_SHA = re.compile(r"^[0-9a-fA-F]{7,40}$")
_DIFF_CAP = 1600


def tools_for(settings: Settings, service: str | None):
    @tool
    def list_recent_commits(limit: int = 10) -> str:
        """List recent commits for this case's service repository. Read-only.

        Args:
            limit: Maximum commits to return
        """
        return list_commits(settings, service, limit)

    @tool
    def read_pull_request(sha: str) -> str:
        """Read the pull request that contains one commit. Read-only.

        Args:
            sha: The commit sha from the commit list
        """
        return read_pull(settings, service, sha)

    @tool
    def read_commit_diff(sha: str) -> str:
        """Read the changed lines of one commit. Read-only.

        Args:
            sha: The commit sha from the commit list
        """
        return read_commit(settings, service, sha)

    return [list_recent_commits, read_pull_request, read_commit_diff]


def list_commits(
    settings: Settings,
    service: str | None,
    limit: int = 10,
    *,
    started_at: datetime | None = None,
) -> str:
    scoped = require_service(service)
    if scoped is None:
        return "No service is set on this case, so GitHub was not queried."
    if not settings.github_token:
        if settings.app_env == "local":
            return _local_commits(settings, scoped)
        return "GitHub is not configured. Set GITHUB_TOKEN."
    if not _API.fullmatch(settings.github_api_url):
        return "GITHUB_API_URL must be an https API host, such as https://api.github.com."
    repo = _repo(settings, scoped)
    if repo is None:
        return "GitHub has no repository for this service. Set GITHUB_ORG or GITHUB_REPOS."
    capped = _limit(limit)
    start, end, anchored = search_span(
        started_at, timedelta(hours=settings.github_lookback_hours)
    )
    span = during(f"{settings.github_lookback_hours} hours", anchored, start)
    params = {"since": stamp(start), "per_page": capped}
    if anchored:
        params["until"] = stamp(end)
    query = urlencode(params)
    url = f"{settings.github_api_url}/repos/{repo}/commits?{query}"
    headers = {
        "Authorization": f"Bearer {settings.github_token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    try:
        body = request_json(
            url,
            headers=headers,
            timeout=settings.connector_timeout_seconds,
        )
    except RateLimited:
        return "GitHub was rate limited, so this query was not finished."
    except ConnectorError as exc:
        return f"GitHub commit list failed for {repo}: {exc}"
    if not isinstance(body, list) or not body:
        return (
            f"No commits on {repo} in {span}."
        )
    lines = []
    for commit in body[:capped]:
        if not isinstance(commit, dict):
            continue
        sha = str(commit.get("sha") or "")[:7]
        detail = commit.get("commit") if isinstance(commit.get("commit"), dict) else {}
        message = str(detail.get("message") or "").splitlines()[0][:200]
        when = ""
        author = detail.get("author") if isinstance(detail.get("author"), dict) else {}
        if isinstance(author, dict):
            when = str(author.get("date") or "")
        if sha or message:
            lines.append(f"{repo} {sha} {when} {message}".strip())
    if not lines:
        return f"GitHub returned no commit text for {repo}."
    return "\n".join(lines)


def read_commit(
    settings: Settings,
    service: str | None,
    sha: str,
    limit: int = 20,
    started_at: datetime | None = None,
) -> str:
    """The changed lines of one commit, capped. Does not write to GitHub."""
    del limit, started_at
    scoped = require_service(service)
    if scoped is None:
        return "No service is set on this case, so the commit was not read."
    commit = sha.strip()
    if not _SHA.fullmatch(commit):
        return "Commit sha must be 7 to 40 hex characters."
    if not settings.github_token:
        if settings.app_env == "local":
            return _local_diff(settings, scoped, commit)
        return "GitHub is not configured. Set GITHUB_TOKEN."
    if not _API.fullmatch(settings.github_api_url):
        return "GITHUB_API_URL must be an https API host, such as https://api.github.com."
    repo = _repo(settings, scoped)
    if repo is None:
        return "GitHub has no repository for this service. Set GITHUB_ORG or GITHUB_REPOS."
    url = f"{settings.github_api_url}/repos/{repo}/commits/{commit}"
    headers = {
        "Authorization": f"Bearer {settings.github_token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    try:
        body = request_json(url, headers=headers, timeout=settings.connector_timeout_seconds)
    except RateLimited:
        return "GitHub was rate limited, so this query was not finished."
    except ConnectorError as exc:
        return f"GitHub commit read failed for {repo} {commit}: {exc}"
    if not isinstance(body, dict):
        return f"GitHub returned no commit text for {repo} {commit}."
    detail = body.get("commit") if isinstance(body.get("commit"), dict) else {}
    message = str(detail.get("message") or "").splitlines()[0][:200]
    author = detail.get("author") if isinstance(detail.get("author"), dict) else {}
    when = str(author.get("date") or "") if isinstance(author, dict) else ""
    full = str(body.get("sha") or commit)[:7]
    patches: list[tuple[str, str]] = []
    files = body.get("files") if isinstance(body.get("files"), list) else []
    for item in files:
        if len(patches) >= 6:
            break
        if not isinstance(item, dict):
            continue
        name = str(item.get("filename") or "")[:200]
        patch = str(item.get("patch") or "")
        if not name or not patch:
            continue
        patches.append((name, patch[:400]))
    text = _format_commit(repo, full, when, message, patches)
    if not patches:
        return _cap(f"{text}\nGitHub returned no patch for {full}.")
    return text


def read_pull(
    settings: Settings,
    service: str | None,
    sha: str,
    limit: int = 20,
    started_at: datetime | None = None,
) -> str:
    """The pull requests that contain this commit. Does not open or change one."""
    del limit, started_at
    scoped = require_service(service)
    if scoped is None:
        return "No service is set on this case, so the pull request was not read."
    commit = sha.strip()
    if not _SHA.fullmatch(commit):
        return "Commit sha must be 7 to 40 hex characters."
    if not settings.github_token:
        if settings.app_env == "local":
            return _local_pull(settings, scoped, commit)
        return "GitHub is not configured. Set GITHUB_TOKEN."
    if not _API.fullmatch(settings.github_api_url):
        return "GITHUB_API_URL must be an https API host, such as https://api.github.com."
    repo = _repo(settings, scoped)
    if repo is None:
        return "GitHub has no repository for this service. Set GITHUB_ORG or GITHUB_REPOS."
    url = f"{settings.github_api_url}/repos/{repo}/commits/{commit}/pulls"
    headers = {
        "Authorization": f"Bearer {settings.github_token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    try:
        body = request_json(url, headers=headers, timeout=settings.connector_timeout_seconds)
    except RateLimited:
        return "GitHub was rate limited, so this query was not finished."
    except ConnectorError as exc:
        return f"GitHub pull request read failed for {repo} {commit}: {exc}"
    if not isinstance(body, list) or not body:
        return f"No pull request for {commit} on {repo}."
    lines: list[str] = []
    for item in body[:5]:
        if not isinstance(item, dict):
            continue
        number = item.get("number")
        if not isinstance(number, int) or number < 1:
            continue
        title = str(item.get("title") or "").splitlines()[0][:200]
        state = str(item.get("state") or "").lower()
        merged = str(item.get("merged_at") or "").strip()
        if merged:
            when = f"merged {merged}"
        elif state == "open":
            when = "open"
        elif state:
            when = state
        else:
            when = "unknown"
        line = f"{repo} #{number} {when} {title}".strip()
        lines.append(line)
    if not lines:
        return f"No pull request for {commit} on {repo}."
    return "\n".join(lines)


def _local_commits(settings: Settings, service: str) -> str:
    path = _safe(settings, service, "commits.txt")
    if path is None or not path.is_file():
        return f"No local commits for {service}."
    lines = [line.strip() for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if not lines:
        return f"No local commits for {service}."
    return "\n".join(lines[:20])


def _local_diff(settings: Settings, service: str, sha: str) -> str:
    path = _safe(settings, service, f"{sha}.diff")
    if path is None or not path.is_file():
        short = _safe(settings, service, f"{sha[:7]}.diff")
        path = short if short is not None and short.is_file() else None
    if path is None:
        return f"No diff for {sha} on {service}."
    return _cap(path.read_text(encoding="utf-8").strip())


def _local_pull(settings: Settings, service: str, sha: str) -> str:
    path = _safe(settings, service, f"{sha}.pr.txt")
    if path is None or not path.is_file():
        short = _safe(settings, service, f"{sha[:7]}.pr.txt")
        path = short if short is not None and short.is_file() else None
    if path is None:
        return f"No pull request for {sha} on {service}."
    lines = [line.strip() for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if not lines:
        return f"No pull request for {sha} on {service}."
    return "\n".join(lines[:5])


def _safe(settings: Settings, service: str, name: str) -> Path | None:
    root = settings.change_dir.resolve()
    path = (root / service / name).resolve()
    if not path.is_relative_to(root):
        return None
    return path


def _format_commit(
    repo: str,
    sha: str,
    when: str,
    message: str,
    patches: list[tuple[str, str]],
) -> str:
    parts = [f"{repo} {sha} {when} {message}".strip()]
    for name, patch in patches:
        parts.append(f"{name}\n{patch}".strip())
    return _cap("\n".join(parts))


def _cap(text: str) -> str:
    if len(text) <= _DIFF_CAP:
        return text
    return text[: _DIFF_CAP - 16].rstrip() + "\nDiff truncated."


def _repo(settings: Settings, service: str) -> str | None:
    repo = mapped_target(settings.github_repos, service)
    if not repo and settings.github_org:
        repo = f"{settings.github_org}/{service}"
    if not repo or not _REPO.fullmatch(repo):
        return None
    return repo


def _limit(limit: int) -> int:
    if limit < 1:
        return 1
    return min(limit, 20)
