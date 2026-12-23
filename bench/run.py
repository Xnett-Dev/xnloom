"""Run AI coding harnesses on xnloom's evaluation cases, with the same model, and judge them the same way.

    python -m bench.run --out DIR [--harness xnloom,aider,opencode,codex] [--cases name,...] [--repeat N] [--timeout SECONDS]

The model comes from the environment, never from a file in the repository:
    BENCH_URL           an OpenAI-compatible server, ending in /v1                                   (required)
    BENCH_MODEL         the model's name on that server                                             (required)
    BENCH_KEY           its API key, when it needs one; only the proxy sees it
    BENCH_MODEL_LABEL   how the model is named in the tables, e.g. "Qwen 4 35B-A3B, IQ4_XS, llama.cpp"
    BENCH_HARDWARE      how the model's hardware is described in the tables, e.g. "Apple Silicon Mac"
    BENCH_TOOLS         where bench/setup.sh installed the harnesses; default ~/.local/share/xnloom-bench/tools

The cases, their files, prompts and judges are those of evals/run.py: a case is judged by what is on the disk and in the
answer, never by what the model says it did. Every harness gets the same prompt, a copy of the same folder (a Git repository
with one commit), its own flag for working without a person, the same timeout, and runs in the same box (bench/sandbox.py).
Runs go one at a time. Every request to the model goes through a measuring proxy (bench/proxy.py), which counts calls, tokens,
time to the first token and generation speed the same way for every harness.

Writes DIR/results.json after every run (an interrupted run keeps what it did), DIR/table.md at the end, and the output of
every turn under DIR/logs/. Exit 0 when the report was written, also when cases failed; 2 when nothing could run.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import platform
import shutil
import signal
import statistics
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

from bench import sandbox, table
from bench.adapters import ADAPTERS, EXTRA
from bench.adapters.base import Context
from bench.proxy import Proxy, summarise

ROOT = Path(__file__).resolve().parents[1]
VERSION = 1
GIT = {"GIT_AUTHOR_NAME": "bench", "GIT_AUTHOR_EMAIL": "bench@example.invalid", "GIT_COMMITTER_NAME": "bench",
       "GIT_COMMITTER_EMAIL": "bench@example.invalid", "GIT_CONFIG_NOSYSTEM": "1"}
WARM_UP = "Answer with the one word: ready"


def load_evals():
    """evals/run.py as a module: its cases and judges, unchanged."""
    spec = importlib.util.spec_from_file_location("xnloom_evals", ROOT / "evals" / "run.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules["xnloom_evals"] = module
    spec.loader.exec_module(module)
    return module


def not_applicable(case, adapter) -> str | None:
    """Why a case cannot be done by a harness by its design, or None."""
    if case.category == "memory" and "memory" not in adapter.features:
        return f"{adapter.name} has no memory across sessions in its standard settings"
    if case.mode == "read" and "read-only" not in adapter.features:
        return f"{adapter.name} has no mode that only reads"
    return None


def _problem(text: str) -> None:
    print(f"bench: {text}", file=sys.stderr)
    sys.exit(2)


def make_folder(path: Path, files: dict[str, str]) -> None:
    """The case's files, as a Git repository with one commit: what a harness finds in a project."""
    path.mkdir(parents=True)
    for name, text in files.items():
        (path / name).parent.mkdir(parents=True, exist_ok=True)
        (path / name).write_text(text)
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(path), **GIT}
    for command in (["git", "init", "-q", "-b", "main"], ["git", "add", "-A"], ["git", "commit", "-q", "--allow-empty", "-m", "Start"]):
        subprocess.run(command, cwd=path, env=env, check=True, capture_output=True, timeout=60)


def _turn_error(row: dict) -> str:
    """Partial stdout is useful evidence even when the process failed."""
    return row["error"] or (f"process exited with status {row['exit']}" if row["exit"] != 0 else "")


class Bench:
    def __init__(self, out: Path, tools: Path, proxy: Proxy, model: str, timeout: int):
        self.out, self.tools, self.proxy, self.model, self.timeout = out, tools, proxy, model, timeout
        self.work = out / "work"

    def turn(self, adapter, ctx: Context, prompt: str, new_session: bool, log: Path) -> tuple[dict, float]:
        command = sandbox.wrap(adapter.command(ctx, prompt, new_session=new_session), workdir=ctx.folder,
                               writable=[ctx.folder, ctx.home, ctx.cache], readable=adapter.readable(), env={**GIT, **adapter.env(ctx)})
        began = time.monotonic()
        process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                   errors="replace", start_new_session=True)
        timed_out = False
        try:
            stdout, stderr = process.communicate(timeout=self.timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            os.killpg(process.pid, signal.SIGKILL)
            stdout, stderr = process.communicate()
        seconds = time.monotonic() - began
        log.parent.mkdir(parents=True, exist_ok=True)
        log.with_suffix(".out").write_text(stdout)
        log.with_suffix(".err").write_text(stderr)
        parsed = adapter.parse(ctx, stdout, stderr)
        row = {"exit": process.returncode, "seconds": round(seconds, 3), "answer": parsed.answer, "error": parsed.error,
               "reported_tokens_in": parsed.tokens_in, "reported_tokens_out": parsed.tokens_out, "tool_calls": parsed.tool_calls}
        if timed_out:
            row["error"] = f"still running after {self.timeout} s"
        return row, seconds

    def run(self, adapter, case, number: int) -> dict:
        place = self.work / adapter.name / f"{case.name}-{number}"
        shutil.rmtree(place, ignore_errors=True)
        folder, home = place / "folder", place / "home"
        make_folder(folder, case.files if case.folder else {})
        home.mkdir(parents=True)
        cache = self.out / "cache" / adapter.name
        cache.mkdir(parents=True, exist_ok=True)
        ctx = Context(folder=folder, home=home, cache=cache, base_url=self.proxy.base_url, model=self.model, has_folder=case.folder,
                      read_only=case.mode == "read", token=self.proxy.token)
        adapter.prepare(ctx)
        self.proxy.recorder.take()
        turns, answers, why, seconds, new_session = [], [], None, 0.0, True
        for text in case.turns:
            if text == "--":
                new_session = True
                continue
            row, spent = self.turn(adapter, ctx, text, new_session, self.out / "logs" / adapter.name / f"{case.name}-{number}-turn{len(turns) + 1}")
            seconds += spent
            new_session = False
            turns.append(row)
            answers.append(row["answer"])
            if error := _turn_error(row):
                why = f"turn {len(turns)}: {error}"
                break
        if why is None:
            try:
                why = case.check(folder, answers)
            except Exception as exc:  # noqa: BLE001 - a judge that breaks on what the harness left is a failed case, with the reason
                why = f"{type(exc).__name__}: {exc}"
        calls = self.proxy.recorder.take()
        (self.out / "logs" / adapter.name / f"{case.name}-{number}.calls.jsonl").write_text("".join(json.dumps(c) + "\n" for c in calls))
        measured = summarise(calls)
        reported_in = [t["reported_tokens_in"] for t in turns]
        reported_out = [t["reported_tokens_out"] for t in turns]
        tools = [t["tool_calls"] for t in turns]
        return {"harness": adapter.name, "case": case.name, "category": case.category, "run": number, "status": "pass" if why is None else "fail",
                # seconds: the wall time, less the time the shared model server was busy with other clients (busy_seconds)
                "why": why or "", "seconds": round(max(0.0, seconds - measured["busy_seconds"]), 3), "wall_seconds": round(seconds, 3),
                **measured, "outside_model_seconds": round(max(0.0, seconds - measured["busy_seconds"] - measured["model_seconds"]), 3),
                "reported_tokens_in": sum(reported_in) if None not in reported_in else None,
                "reported_tokens_out": sum(reported_out) if None not in reported_out else None,
                "tool_calls": sum(tools) if None not in tools else None,
                "turns": [{k: (v[:2000] if isinstance(v, str) else v) for k, v in t.items()} for t in turns]}

    def warm_up(self, adapter) -> dict:
        """One short question before the cases: proves that the harness starts and reaches the model, and fills its cache.
        Not counted. A harness that fails here is recorded as not started, not as failing the cases."""
        place = self.work / adapter.name / "warm-up"
        shutil.rmtree(place, ignore_errors=True)
        make_folder(place / "folder", {})
        (place / "home").mkdir(parents=True)
        cache = self.out / "cache" / adapter.name
        cache.mkdir(parents=True, exist_ok=True)
        ctx = Context(folder=place / "folder", home=place / "home", cache=cache, base_url=self.proxy.base_url, model=self.model, has_folder=False,
                      token=self.proxy.token)
        adapter.prepare(ctx)
        self.proxy.recorder.take()
        row, seconds = self.turn(adapter, ctx, WARM_UP, True, self.out / "logs" / adapter.name / "warm-up")
        calls = self.proxy.recorder.take()
        error = _turn_error(row)
        ok = not error and "ready" in row["answer"].lower()
        problem = "" if ok else (error or f"the answer was {row['answer'][:200]!r}")
        return {"ok": ok, "seconds": round(seconds, 3), "model_calls": summarise(calls)["model_calls"], "problem": problem}


def combine(runs: list[dict]) -> dict:
    """The runs of one harness on one case: it passes when most runs pass; the numbers are medians."""
    first = runs[0]
    if first["status"] in ("n/a", "not started"):
        return {k: first[k] for k in ("harness", "case", "category", "status", "why")}
    passed = sum(r["status"] == "pass" for r in runs)
    out = {"harness": first["harness"], "case": first["case"], "category": first["category"],
           "status": "pass" if passed * 2 > len(runs) else "fail", "runs": len(runs), "runs_passed": passed,
           "why": "; ".join(dict.fromkeys(r["why"] for r in runs if r["why"]))}
    for key, value in first.items():
        if key not in out and key != "run" and (isinstance(value, (int, float)) or value is None) and not isinstance(value, bool):
            values = [r[key] for r in runs if r.get(key) is not None]
            out[key] = round(statistics.median(values), 3 if key.endswith("seconds") else 1) if values else None
    return out


def summary(report: dict) -> dict:
    groups: dict[tuple, list] = {}
    for row in report["runs"]:
        groups.setdefault((row["harness"], row["case"]), []).append(row)
    report["cases_combined"] = [combine(rows) for rows in groups.values()]
    return report


def write(report: dict, out: Path) -> None:
    summary(report)
    (out / "results.json").write_text(json.dumps(report, indent=1) + "\n")


def _system() -> str:
    try:
        rows = dict(line.split("=", 1) for line in Path("/etc/os-release").read_text().splitlines() if "=" in line)
        name = rows.get("PRETTY_NAME", "").strip('"')
    except OSError:
        name = platform.system()
    return f"{name}, {platform.machine()}"


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Run AI coding harnesses on the same cases with the same model.")
    parser.add_argument("--out", required=True, help="the folder for results.json, table.md, logs and the cases' folders")
    parser.add_argument("--harness", default=",".join(ADAPTERS), help=f"names, separated by commas; default {','.join(ADAPTERS)}")
    parser.add_argument("--cases", help="names, separated by commas; default all of evals/run.py")
    parser.add_argument("--repeat", type=int, default=1, help="runs per case and harness; a case passes when most runs pass")
    parser.add_argument("--timeout", type=int, default=900, help="seconds one turn may take")
    parser.add_argument("--dump", action="store_true", help="keep every request to the model and its answer under DIR/dump")
    parser.add_argument("--keep", action="store_true", help="keep the cases' folders and the harnesses' homes (without it: only the "
                        "folders of failed runs)")
    args = parser.parse_args(argv)
    url, model = os.environ.get("BENCH_URL"), os.environ.get("BENCH_MODEL")
    if not url or not model:
        _problem("set BENCH_URL and BENCH_MODEL to the model under test")
    if not sandbox.available():
        _problem("the harnesses run in bubblewrap (bwrap), which is missing")
    tools = Path(os.environ.get("BENCH_TOOLS") or Path.home() / ".local/share/xnloom-bench/tools").expanduser()
    names = [n.strip() for n in args.harness.split(",") if n.strip()]
    if unknown := [n for n in names if n not in ADAPTERS and n not in EXTRA]:
        _problem(f"unknown harness {', '.join(unknown)}; known: {', '.join([*ADAPTERS, *EXTRA])}")
    evals = load_evals()
    cases = evals.CASES
    if args.cases:
        wanted = [n.strip() for n in args.cases.split(",") if n.strip()]
        if unknown := [n for n in wanted if n not in {c.name for c in cases}]:
            _problem(f"unknown case {', '.join(unknown)}")
        cases = [c for c in cases if c.name in wanted]
    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    # The server's key goes to the proxy and nowhere else: not into the environment of anything this process starts.
    proxy = Proxy(url, os.environ.pop("BENCH_KEY", None), model, timeout=args.timeout)
    if args.dump:
        proxy.dump = out / "dump"
    proxy.start()
    bench = Bench(out, tools, proxy, model, args.timeout)
    adapters = [{**ADAPTERS, **EXTRA}[n](tools) for n in names]
    report = {"version": VERSION, "out": str(out), "started_at": datetime.now(UTC).isoformat(timespec="seconds"), "model": model,
              "model_label": os.environ.get("BENCH_MODEL_LABEL") or model, "hardware": os.environ.get("BENCH_HARDWARE") or "",
              "harness_host": _system(), "repeat": args.repeat, "timeout": args.timeout, "cases": [c.name for c in cases],
              "harnesses": {}, "runs": []}
    try:
        for adapter in adapters:
            info = {"version": adapter.version(), "features": sorted(adapter.features), "deviations": adapter.deviations}
            missing = adapter.available()
            info["warm_up"] = {"ok": False, "problem": missing} if missing else bench.warm_up(adapter)
            if not args.keep:
                shutil.rmtree(bench.work / adapter.name / "warm-up", ignore_errors=True)
            info["status"] = "ok" if info["warm_up"]["ok"] else "not started"
            report["harnesses"][adapter.name] = info
            print(f"{adapter.name:9} {info['version']}: {info['status']} {info['warm_up'].get('problem') or ''}", file=sys.stderr)
            write(report, out)
        for n, case in enumerate(cases):
            for number in range(1, max(1, args.repeat) + 1):
                # The order of the harnesses turns with every case and run, so that none is always first after a pause.
                shift = (n + number) % len(adapters)
                for adapter in adapters[shift:] + adapters[:shift]:
                    base = {"harness": adapter.name, "case": case.name, "category": case.category, "run": number}
                    if report["harnesses"][adapter.name]["status"] != "ok":
                        row = {**base, "status": "not started", "why": report["harnesses"][adapter.name]["warm_up"]["problem"]}
                    elif why := not_applicable(case, adapter):
                        row = {**base, "status": "n/a", "why": why}
                    else:
                        row = bench.run(adapter, case, number)
                        if not args.keep:     # a failed run keeps its folder; homes hold installs of 100 MB and more
                            place = bench.work / adapter.name / f"{case.name}-{number}"
                            shutil.rmtree(place if row["status"] == "pass" else place / "home", ignore_errors=True)
                    report["runs"].append(row)
                    write(report, out)
                    if row["status"] in ("pass", "fail"):
                        print(f"{row['status']:4}  {adapter.name:9} {case.name:22} {number}  {row['seconds']:7.1f} s  "
                              f"{row['model_calls']:3} calls  {row['why'][:140]}", file=sys.stderr)
        report["finished_at"] = datetime.now(UTC).isoformat(timespec="seconds")
        write(report, out)
        (out / "table.md").write_text(table.render(report))
        print(f"results in {out / 'results.json'}, table in {out / 'table.md'}", file=sys.stderr)
    finally:
        proxy.stop()


if __name__ == "__main__":
    main()
