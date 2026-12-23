"""Compare two reports of evals/run.py: is the candidate better, the same or worse than the baseline?

    python evals/compare.py baseline.json candidate.json

Prints {"verdict": "better" | "same" | "worse", "reasons": [...], "cases": [{"name", "baseline", "candidate"}]}.

The rules, in order:
  worse   a case that passed in the baseline fails in the candidate, or a case of the baseline is missing
  better  the candidate passes a case the baseline failed, and nothing got worse
  worse   the same cases pass, but the candidate needs clearly more: 25 % more output tokens, tool calls or time
  better  the same cases pass, and the candidate needs clearly less: 15 % fewer output tokens or tool calls, and no more time
  same    everything else
Time alone never makes a candidate better: it depends on what else the machine did. Reports of different models are
compared, and the reasons say so, because the verdict then says more about the model than about the harness.

Exit 0 with the verdict, 2 when a report cannot be read.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

MORE, LESS = 1.25, 0.85


def _load(path: str) -> dict:
    try:
        report = json.loads(Path(path).read_text())
        {c["name"]: c["passed"] for c in report["cases"]}  # noqa: B018 - only checks the shape
        return report
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"compare: {path} is not a report of evals/run.py: {exc}", file=sys.stderr)
        sys.exit(2)


def _total(cases: list[dict], key: str) -> float:
    return sum(c.get(key) or 0 for c in cases)


def compare(baseline: dict, candidate: dict) -> dict:
    old = {c["name"]: c for c in baseline["cases"]}
    new = {c["name"]: c for c in candidate["cases"]}
    reasons = []
    if baseline.get("model") != candidate.get("model"):
        reasons.append(f"different models: {baseline.get('model')} and {candidate.get('model')}")
    lost = [n for n, c in old.items() if c["passed"] and n in new and not new[n]["passed"]]
    missing = [n for n in old if n not in new]
    won = [n for n, c in new.items() if c["passed"] and n in old and not old[n]["passed"]]
    rows = [{"name": n, "baseline": old[n]["passed"] if n in old else None, "candidate": new[n]["passed"] if n in new else None}
            for n in dict.fromkeys([*old, *new])]
    if lost or missing:
        reasons += [f"{n} passed before and fails now: {new[n]['why']}" for n in lost]
        reasons += [f"{n} was not run" for n in missing]
        return {"verdict": "worse", "reasons": reasons, "cases": rows}
    if won:
        reasons += [f"{n} fails before and passes now" for n in won]
        return {"verdict": "better", "reasons": reasons, "cases": rows}
    # The same cases pass: compare what they cost, over the cases both ran.
    shared = [n for n in old if n in new]
    a, b = [old[n] for n in shared], [new[n] for n in shared]
    ratios = {key: (_total(b, key) / _total(a, key)) if _total(a, key) else 1.0 for key in ("tokens_out", "tool_calls", "seconds")}
    if heavier := [k for k, r in ratios.items() if r >= MORE]:
        reasons += [f"{k.replace('_', ' ')}: {_total(a, k):g} before, {_total(b, k):g} now" for k in heavier]
        return {"verdict": "worse", "reasons": reasons, "cases": rows}
    if ratios["seconds"] <= 1.0 and (lighter := [k for k in ("tokens_out", "tool_calls") if ratios[k] <= LESS]):
        reasons += [f"{k.replace('_', ' ')}: {_total(a, k):g} before, {_total(b, k):g} now" for k in lighter]
        return {"verdict": "better", "reasons": reasons, "cases": rows}
    reasons.append(f"the same {sum(new[n]['passed'] for n in shared)} of {len(shared)} cases pass, at about the same cost")
    return {"verdict": "same", "reasons": reasons, "cases": rows}


def main(argv: list[str] | None = None) -> None:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 2:
        print("usage: compare.py baseline.json candidate.json", file=sys.stderr)
        sys.exit(2)
    print(json.dumps(compare(_load(args[0]), _load(args[1])), indent=1))


if __name__ == "__main__":
    main()
