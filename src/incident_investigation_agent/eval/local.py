"""Search the sample files for the twenty incidents.

This does not call a model. A hypothesis is left empty, so cause match stays 0.
Token cost stays empty because no provider was asked.
"""

from __future__ import annotations

import re
import time
from pathlib import Path

from incident_investigation_agent.core.config import Settings
from incident_investigation_agent.eval.cases import CASES
from incident_investigation_agent.eval.score import Attempt
from incident_investigation_agent.infrastructure.connectors.cloudwatch import search_cloudwatch_logs
from incident_investigation_agent.infrastructure.connectors.github import list_commits, read_commit
from incident_investigation_agent.infrastructure.connectors.local_logs import search_local_logs

_LOG_WORDS = ("timeout", "500", "error", "deploy", "vault")
_STAMP = re.compile(r"\d{4}-\d{2}-\d{2}T")
_SHA = re.compile(r"\b[0-9a-fA-F]{7,40}\b")
_REPO = Path(__file__).resolve().parents[3]


def run_local(root: Path | None = None) -> dict[str, Attempt]:
    """One attempt per case, from examples/logs and examples/changes."""
    base = root or _REPO
    settings = _settings(base)
    attempts: dict[str, Attempt] = {}
    for case in CASES:
        started = time.perf_counter()
        cited: list[str] = []
        tools: list[str] = []
        commits = ""
        for name in case.tools:
            if name == "list_recent_commits" or (name == "read_commit_diff" and not commits):
                commits = list_commits(settings, case.service, 10)
            text = _call(settings, case.service, name, commits)
            tools.append(name)
            row = _cite(text)
            if row:
                cited.append(row)
        attempts[case.id] = Attempt(
            finished=True,
            cited=tuple(cited),
            tools=tuple(tools),
            duration_seconds=time.perf_counter() - started,
        )
    return attempts


def _call(settings: Settings, service: str, name: str, commits: str) -> str:
    if name == "search_logs":
        return _logs(settings, service)
    if name == "search_cloudwatch":
        return search_cloudwatch_logs(settings, service, "timeout", 20)
    if name == "list_recent_commits":
        return commits
    if name == "read_commit_diff":
        found = _SHA.search(commits)
        sha = found.group(0) if found else "0000000"
        return read_commit(settings, service, sha)
    return ""


def _logs(settings: Settings, service: str) -> str:
    seen: list[str] = []
    for word in _LOG_WORDS:
        text = search_local_logs(settings, service, word, 20)
        for line in text.splitlines():
            if _STAMP.search(line) and line not in seen:
                seen.append(line)
    return "\n".join(seen)


def _cite(text: str) -> str | None:
    """Keep a tool result only when it is a log line or a diff. A miss is not evidence."""
    if not text:
        return None
    if _STAMP.search(text) or "pool_size" in text or "diff --git" in text:
        return text
    return None


def _settings(root: Path) -> Settings:
    logs = root / "examples" / "logs"
    changes = root / "examples" / "changes"
    return Settings(
        model_provider="ollama",
        ollama_host="http://127.0.0.1:11434",
        ollama_model="unused",
        bedrock_model_id="unused",
        aws_region="us-west-2",
        log_dir=logs,
        change_dir=changes,
        case_dir=root / ".case",
        database_url="sqlite+pysqlite://",
        app_env="local",
        connectors=("local_logs", "github"),
        github_token="",
    )
