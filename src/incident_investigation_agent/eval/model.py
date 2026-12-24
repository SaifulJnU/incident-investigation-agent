"""Score the twenty incidents with a live model note over the sample files.

The tools are the local file searches. The model writes one short note from
those lines. It does not call tools in a loop, so the run stays bounded.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from pathlib import Path

from incident_investigation_agent.eval.cases import CASES, IncidentCase
from incident_investigation_agent.eval.local import run_local
from incident_investigation_agent.eval.score import Attempt

_REPO = Path(__file__).resolve().parents[3]
_ASK = (
    "You are scoring an incident investigation. Read only the evidence below. "
    "Write at most four short lines: Impact, Leading cause, Alternative, Confidence. "
    "Quote words from the evidence in the leading cause. "
    "If the evidence does not support a cause, say the evidence is missing. "
    "Do not invent a metric, a stack trace, or a host that is not in the evidence.\n\n"
    "Case: {summary}\n\nEvidence:\n{evidence}\n"
)


def run_model(
    root: Path | None = None,
    *,
    host: str = "http://127.0.0.1:11434",
    model: str = "llama3.1",
) -> dict[str, Attempt]:
    """One attempt per case. Evidence comes from the sample files; the note is the model."""
    base = root or _REPO
    print("Searching sample files...", flush=True)
    local = run_local(base)
    print(f"Calling {model} for {len(CASES)} cases...", flush=True)
    attempts: dict[str, Attempt] = {}
    for index, case in enumerate(CASES, start=1):
        print(f"[{index}/{len(CASES)}] {case.id}", flush=True)
        attempts[case.id] = _one(case, local[case.id], host=host, model=model)
    return attempts


def _one(
    case: IncidentCase,
    local: Attempt,
    *,
    host: str,
    model: str,
) -> Attempt:
    evidence = "\n".join(f"- {row}" for row in local.cited) or "- none"
    prompt = _ASK.format(summary=case.summary, evidence=evidence)
    started = time.perf_counter()
    note, _tokens = _complete(host, model, prompt)
    duration = time.perf_counter() - started
    finished = note is not None
    return Attempt(
        finished=finished or local.finished,
        hypothesis=note or "",
        cited=local.cited,
        tools=local.tools,
        findings=(),
        duration_seconds=(local.duration_seconds or 0) + duration,
        token_cost=None,
    )


def _complete(host: str, model: str, prompt: str) -> tuple[str | None, int | None]:
    """One Ollama generate call. A timeout is tried once more. Empty when the host does not answer."""
    text, tokens, timed_out = _generate(host, model, prompt)
    if text is not None or not timed_out:
        return text, tokens
    print("  model call timed out; trying once more", flush=True)
    text, tokens, _again = _generate(host, model, prompt)
    return text, tokens


def _generate(
    host: str, model: str, prompt: str
) -> tuple[str | None, int | None, bool]:
    url = host.rstrip("/") + "/api/generate"
    payload = json.dumps(
        {
            "model": model,
            "prompt": prompt,
            "stream": False,
            "options": {"temperature": 0, "num_predict": 220},
        }
    ).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=90) as response:
            body = json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError) as exc:
        print(f"  model call failed: {exc.__class__.__name__}", flush=True)
        return None, None, _timed_out(exc)
    if not isinstance(body, dict):
        return None, None, False
    text = str(body.get("response") or "").strip()
    if not text:
        return None, None, False
    incoming = body.get("prompt_eval_count")
    outgoing = body.get("eval_count")
    tokens = None
    if isinstance(incoming, int) and isinstance(outgoing, int):
        tokens = incoming + outgoing
    return text, tokens, False


def _timed_out(exc: BaseException) -> bool:
    if isinstance(exc, TimeoutError):
        return True
    reason = getattr(exc, "reason", None)
    if isinstance(reason, TimeoutError):
        return True
    return "timed out" in str(reason or exc).lower()
