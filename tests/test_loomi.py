"""Loomi: one spec (src/xnloom/loomi.json) for the app and the terminal, its files in brand/loomi drawn from it, and its
settings for the terminal in config.yaml. The rules themselves are tested where they run: ui/tests/loomi.spec.ts and
tui/src/loomi.rs, both with tests/loomi_cases.json."""
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from xnloom import config

ROOT = Path(__file__).resolve().parents[1]
SPEC = json.loads((ROOT / "src/xnloom/loomi.json").read_text())
CASES = json.loads((ROOT / "tests/loomi_cases.json").read_text())


def test_every_rule_names_a_state_and_every_state_a_look():
    states = SPEC["states"]
    for name, state in states.items():
        assert state["visual"] in SPEC["visuals"], name
        assert state["message"].endswith((".", "...")), name
    for table in ("events", "tools", "rules", "sessions", "background"):
        for key, pair in SPEC[table].items():
            assert pair[0] in states, f"{table}.{key}"
            assert len(pair) in (1, 2), f"{table}.{key}"
    assert states["thinking"]["message"] == "Looming..."
    assert states["idle"]["message"] == "Ready to weave."
    for key, value in SPEC["settings"].items():
        assert isinstance(value, bool) or value in SPEC["choices"][key], key


def test_the_owners_messages_are_all_there_and_none_twice_for_different_activities():
    said = {s["message"] for s in SPEC["states"].values()}
    said |= {p[1] for t in ("events", "tools", "rules", "sessions", "background") for p in SPEC[t].values() if len(p) > 1}
    wanted = ["Looming...", "Gathering threads...", "Weaving memories...", "Finding the right thread...", "Weaving...", "Connecting threads...",
              "Untangling...", "Learning new patterns...", "Refining the weave...", "Checking the weave...", "All threads connected.",
              "Ready to weave.", "Waiting for your thread...", "A loose thread...", "Finalizing the weave...", "Following the thread...",
              "Exploring the weave...", "Weaving context...", "Pattern matching...", "Thread by thread...", "Building the weave...",
              "Strengthening the weave...", "Reweaving...", "Tightening the threads...", "Preparing the loom...", "Weaving knowledge...",
              "Untangling complexity...", "Bringing threads together...", "Spinning up workers...", "Connecting the pieces..."]
    assert set(wanted) <= said, set(wanted) - said
    # Kept for when an event exists that means them; never shown before.
    assert not set(SPEC["reserved"]) & said


def test_the_shared_cases_cover_every_state_and_session_status():
    reached = {c["state"] for c in CASES["tasks"]} | {c["state"] for c in CASES["sessions"] if c["state"]}
    assert set(SPEC["states"]) - {"learning"} <= reached       # learning comes from sessions and the background only
    assert set(SPEC["sessions"]) <= {c["status"] for c in CASES["sessions"]}


def test_the_files_of_brand_loomi_are_drawn_from_the_spec():
    found = subprocess.run([sys.executable, "brand/loomi/make.py", "--check"], cwd=ROOT, capture_output=True, text=True)
    assert found.returncode == 0, found.stdout
    for visual in SPEC["visuals"]:
        for path in (f"brand/loomi/loomi-{visual}.svg", f"brand/loomi/static/loomi-{visual}.svg", f"brand/loomi/png/loomi-{visual}-256.png"):
            assert (ROOT / path).is_file(), path
        for size in ("micro", "compact", "welcome"):
            frames = json.loads((ROOT / f"brand/loomi/terminal/{size}/{visual}.json").read_text())
            assert frames["visual"] == visual and frames["frames"], (size, visual)


def test_the_figure_keeps_to_the_colours_of_the_brand():
    brand = json.loads((ROOT / "src/xnloom/brand.json").read_text())["colors"]
    allowed = {c.lower() for c in [*brand["mark"], brand["accent"], *SPEC["palette"].values(), "#0d2340"]}
    for path in (ROOT / "brand/loomi").rglob("*.svg"):
        used = {c.lower() for c in re.findall(r"#[0-9a-fA-F]{6}\b", path.read_text())}
        assert used <= allowed, (path.name, used - allowed)
    assert not any(c in (ROOT / "ui/src/loomi/loomi.css").read_text() for c in ("purple", "violet", "magenta"))


def test_the_terminal_settings_are_checked_in_config_yaml(tmp_path):
    good = tmp_path / "good.yaml"
    good.write_text("loomi:\n  mode: minimal\n  animations: false\n  charset: ascii\n")
    assert config.load(good).loomi == {"mode": "minimal", "animations": False, "charset": "ascii"}
    for text, why in [("loomi:\n  mode: loud\n", "mode is one of minimal, loomi, animated"),
                      ("loomi:\n  show: maybe\n", "show is true or false"),
                      ("loomi:\n  colour: blue\n", "unknown colour"),
                      ("loomi: minimal\n", "give the settings by name")]:
        bad = tmp_path / "bad.yaml"
        bad.write_text(text)
        with pytest.raises(config.ConfigError, match=why):
            config.load(bad)


def test_xnloom_tui_passes_the_settings_to_the_terminal(tmp_path, monkeypatch):
    from xnloom.cli import main
    monkeypatch.setenv("XNLOOM_HOME", str(tmp_path))
    monkeypatch.delenv("XNLOOM_LOOMI", raising=False)
    (tmp_path / "config.yaml").write_text("loomi:\n  mode: loomi\n  size: small\n")
    seen = {}

    from xnloom.server import local
    monkeypatch.setattr(local, "ensure", lambda: {"url": "http://127.0.0.1:1", "token": "t"})
    reads = []
    load = main.config.load
    monkeypatch.setattr(main.config, "load", lambda: reads.append(True) or load())
    monkeypatch.setattr(main.shutil, "which", lambda name: "/bin/true")
    monkeypatch.setattr(main.os, "execv", lambda program, argv: seen.update(env=dict(os.environ)))
    main.tui(type("A", (), {"profile": None})())
    assert len(reads) == 1
    assert json.loads(seen["env"]["XNLOOM_LOOMI"]) == {"mode": "loomi", "size": "small"}
