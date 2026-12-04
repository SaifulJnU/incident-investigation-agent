"""Print scores for the twenty incidents.

    python -m incident_investigation_agent.eval
    python -m incident_investigation_agent.eval --results runs.json
    python -m incident_investigation_agent.eval --local

A missing results file prints the case list and does not invent a score.
`--local` searches examples/ and leaves the hypothesis empty.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from incident_investigation_agent.eval.cases import CASES
from incident_investigation_agent.eval.local import run_local
from incident_investigation_agent.eval.score import Attempt, render, score_all


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Score the twenty labeled incidents.")
    parser.add_argument("--results", type=Path, help="JSON object of case id to one run")
    parser.add_argument(
        "--local",
        action="store_true",
        help="Score the sample log and commit files. No model is called.",
    )
    args = parser.parse_args(argv)
    if args.local:
        print(
            "Local files under examples/. No model wrote a note, so cause match is 0. "
            "Token cost was not reported. This is not a model accuracy."
        )
        print(render(score_all(run_local())))
        return
    if args.results is None:
        print(f"{len(CASES)} labeled incidents. No run is recorded, so no score is printed.")
        for case in CASES:
            print(f"{case.id}  {case.kind}  {case.service}")
        return
    attempts = _load(args.results)
    print(render(score_all(attempts)))


def _load(path: Path) -> dict[str, Attempt]:
    if not path.is_file():
        raise SystemExit(f"Results not found: {path}")
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise SystemExit("Results must be a JSON object keyed by case id.")
    attempts: dict[str, Attempt] = {}
    for case_id, body in raw.items():
        if not isinstance(body, dict):
            raise SystemExit(f"{case_id} must be an object.")
        attempts[str(case_id)] = Attempt(
            finished=bool(body.get("finished")),
            hypothesis=str(body.get("hypothesis") or ""),
            cited=tuple(str(item) for item in body.get("cited") or []),
            tools=tuple(str(item) for item in body.get("tools") or []),
            findings=tuple(str(item) for item in body.get("findings") or []),
            duration_seconds=_optional_float(body.get("duration_seconds")),
            token_cost=_optional_float(body.get("token_cost")),
        )
    return attempts


def _optional_float(value: object) -> float | None:
    if value is None or value == "":
        return None
    return float(value)


if __name__ == "__main__":
    try:
        main()
    except BrokenPipeError:
        sys.exit(0)
