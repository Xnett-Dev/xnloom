"""The brand: one source (src/xnloom/brand.json), the name in lower case everywhere, and the app's metadata and logo files in
step with it. A component that writes the name its own way, or a file that still spells it the old way, fails here."""
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

from xnloom import brand

ROOT = Path(__file__).resolve().parents[1]
# The old spellings, put together so that this file does not hold them. XNLOOM_ starts environment variables, which stay.
OLD = re.compile(r"\b(" + "|".join(["Xn" + "Loom", "XN" + "Loom", "XN" + "loom", "Xn" + "loom"]) + r")\b|\bXN" + r"LOOM\b(?!_)")


def tracked() -> list[Path]:
    if not (ROOT / ".git").exists():
        # A release archive is a source tree without a Git index.
        skip = {".pytest_cache", ".ruff_cache", "__pycache__", "node_modules", "test-results", "target", ".venv"}
        return [p for p in ROOT.rglob("*") if not skip.intersection(p.relative_to(ROOT).parts)
                and not p.is_relative_to(ROOT / "src/xnloom/server/ui") and p.is_file()]
    names = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard"], cwd=ROOT, capture_output=True,
                           text=True, check=True).stdout.split()
    return [ROOT / n for n in names if (ROOT / n).is_file()]


def test_the_name_is_lower_case_and_its_parts_begin_with_it():
    assert brand.NAME == brand.NAME.lower() == brand.BRAND["command"] == "xnloom"
    assert brand.BYLINE == f"{brand.NAME}, by {brand.COMPANY}"
    for key, part in brand.PARTS.items():
        assert part.startswith(brand.NAME + " "), key
        assert part[len(brand.NAME):] == part[len(brand.NAME):].lower() or part.endswith((" CLI", " TUI")), key
    assert brand.repository("skills") == f"https://github.com/{brand.BRAND['github']['organisation']}/xnloom-skills"


def test_no_file_spells_the_name_the_old_way():
    found = []
    for path in tracked():
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        found += [f"{path.relative_to(ROOT)}:{text.count(chr(10), 0, m.start()) + 1}: {m.group(0)}" for m in OLD.finditer(text)]
    assert not found, "\n".join(found)


def test_the_app_metadata_follows_the_brand():
    conf = json.loads((ROOT / "desktop/tauri.conf.json").read_text())
    assert conf["productName"] == brand.NAME
    assert [w["title"] for w in conf["app"]["windows"]] == [brand.PARTS["desktop"]]
    entry = dict(line.split("=", 1) for line in (ROOT / "packaging/xnloom.desktop").read_text().splitlines() if "=" in line)
    assert (entry["Name"], entry["Comment"]) == (brand.PARTS["desktop"], brand.TAGLINE)
    assert '<title>%brand.name%</title>' in (ROOT / "ui/index.html").read_text()


def test_the_interface_shows_the_logo_files_of_the_brand():
    assert (ROOT / "ui/public/logo.svg").read_text() == (ROOT / brand.BRAND["assets"]["mark"]).read_text()
    assert (ROOT / "ui/public/wordmark.svg").read_text() == (ROOT / brand.BRAND["assets"]["wordmark_on_dark"]).read_text()
    for asset in brand.BRAND["assets"].values():
        assert (ROOT / asset).is_file(), asset
    fonts = json.loads((ROOT / "ui/package.json").read_text())["dependencies"]
    assert {"@fontsource-variable/space-grotesk", "@fontsource-variable/inter", "@fontsource-variable/jetbrains-mono"} <= set(fonts)


def test_the_logo_files_are_those_brand_make_draws():
    pytest.importorskip("fontTools")
    pytest.importorskip("uharfbuzz")
    if not (ROOT / "ui/node_modules/@fontsource-variable/space-grotesk").is_dir():
        pytest.skip("the interface's packages are not installed (npm ci in ui/)")
    done = subprocess.run([sys.executable, str(ROOT / "brand/make.py"), "--check"], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
