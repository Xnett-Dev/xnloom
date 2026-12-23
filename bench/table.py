"""The Markdown tables of a benchmark report.

    python -m bench.table results.json                      # print the tables
    python -m bench.table results.json --readme README.md   # put them between the markers of the README's Benchmarks section

Only numbers of the report; no claims. The model is named by BENCH_MODEL_LABEL as recorded in the report.
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
from pathlib import Path

START, END = "<!-- bench:start -->", "<!-- bench:end -->"


def _median(values):
    values = [v for v in values if v is not None]
    return statistics.median(values) if values else None


def _n(value, digits: int = 0, unit: str = "") -> str:
    if value is None:
        return "–"
    return f"{value:,.{digits}f}{unit}".replace(",", " ")


def _cell(row: dict | None) -> str:
    if row is None:
        return "–"
    if row["status"] == "n/a":
        return "n/a"
    if row["status"] == "not started":
        return "not started"
    runs = row.get("runs", 1)
    mark = "pass" if row["status"] == "pass" else "**fail**"
    score = f" {row['runs_passed']}/{runs}" if runs > 1 else ""
    return f"{mark}{score}, {_n(row.get('seconds'))} s"


def _clean(report: dict):
    """Paths of the machine the benchmark ran on are left out of what is published."""
    places = [p for p in (report.get("out"), str(Path.home())) if p]

    def clean(text: str) -> str:
        for place in places:
            text = text.replace(place, "…")
        return text.replace("\n", " ").replace("|", "\\|")
    return clean


def render(report: dict) -> str:
    clean = _clean(report)
    combined = report.get("cases_combined") or []
    harnesses = list(report["harnesses"])
    cases = report["cases"]
    by = {(r["harness"], r["case"]): r for r in combined}
    runs = report["runs"]
    lines = []
    when = (report.get("finished_at") or report["started_at"])[:10]
    unfinished = "" if report.get("finished_at") else " (not finished)"
    lines.append(f"Run of {when}{unfinished}: {len(cases)} cases, {report['repeat']} run(s) each, timeout {report['timeout']} s per turn. "
                 f"Model: {report['model_label']}" + (f", on {report['hardware']}" if report.get("hardware") else "") +
                 f". Harnesses on {report['harness_host']}.")
    lines.append("")
    lines.append("| Harness | Version | Passed | Time, all cases | Model calls | Tokens in | Tokens out | Generation | First token | Outside the model |")
    lines.append("|---|---|---|---|---|---|---|---|---|---|")
    for name in harnesses:
        info = report["harnesses"][name]
        mine = [by.get((name, c)) for c in cases]
        done = [r for r in mine if r and r["status"] in ("pass", "fail")]
        if info["status"] != "ok":
            lines.append(f"| {name} | {info['version']} | not started: {clean(info['warm_up'].get('problem', ''))[:80]} | | | | | | | |")
            continue
        raw = [r for r in runs if r["harness"] == name and r["status"] in ("pass", "fail")]

        def total(key, rows=done):
            return sum(r.get(key) or 0 for r in rows)
        na = sum(1 for r in mine if r and r["status"] == "n/a")
        lines.append(
            f"| {name} | {info['version']} | {sum(r['status'] == 'pass' for r in done)} of {len(done)}" + (f" ({na} n/a)" if na else "") +
            f" | {_n(total('seconds'))} s | {_n(total('model_calls'))} | {_n(total('tokens_in'))} | {_n(total('tokens_out'))} "
            f"| {_n(_median(r.get('generation_tps') for r in raw), 0, ' tok/s')} | {_n(_median(r.get('first_token_ms') for r in raw), 0, ' ms')} "
            f"| {_n(total('outside_model_seconds'))} s |")
    lines.append("")
    lines.append("| Case | " + " | ".join(harnesses) + " |")
    lines.append("|---|" + "---|" * len(harnesses))
    for case in cases:
        lines.append(f"| {case} | " + " | ".join(_cell(by.get((h, case))) for h in harnesses) + " |")
    lines.append("")
    lines.append("Passed: judged by the files on disk and the answer, by the judges of `evals/run.py`; with several runs, a case passes "
                 "when most runs pass, and the numbers are medians per case, summed. Tokens, model calls, generation speed and first "
                 "token: measured by the benchmark's proxy for every harness alike (median over runs). Outside the model: time of the "
                 "case minus the time in which a request to the model was open (start-up, tools, tests, the harness itself). "
                 "n/a: the harness has no such feature in its standard settings.")
    failures = [r for r in combined if r["status"] == "fail"]
    if failures:
        lines.append("")
        lines.append("Why cases failed:")
        lines.append("")
        for r in failures:
            lines.append(f"- {r['harness']}, {r['case']}: {clean(r['why'])[:300]}")
    return "\n".join(lines) + "\n"


def into_readme(readme: Path, text: str) -> None:
    content = readme.read_text()
    if START not in content or END not in content:
        raise SystemExit(f"{readme} has no {START} … {END} markers")
    before, rest = content.split(START, 1)
    _, after = rest.split(END, 1)
    readme.write_text(f"{before}{START}\n{text}{END}{after}")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="The Markdown tables of a benchmark report.")
    parser.add_argument("results")
    parser.add_argument("--readme", help="put the tables between the bench markers of this file")
    args = parser.parse_args(argv)
    report = json.loads(Path(args.results).read_text())
    if "cases_combined" not in report:
        from bench.run import summary
        summary(report)
    text = render(report)
    if args.readme:
        into_readme(Path(args.readme), text)
    else:
        sys.stdout.write(text)


if __name__ == "__main__":
    main()
