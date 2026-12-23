"""Write the licences of everything that is compiled into the programs: notices.py <source> <out> <cargo project>...

The Python packages are installed whole and carry their own licence files; with XN_PYTHON_LIB (the environment they are
installed in) their licences are checked as well. Stops when a compiled part has no known licence, and when any part can only
be used under terms that would bind xnloom itself (GPL, AGPL, SSPL, BUSL, non-commercial or proprietary terms)."""
import json
import os
import re
import subprocess
import sys
from email.parser import Parser
from pathlib import Path

# Terms that a part would pass on to xnloom. The LGPL is not among them: it binds changes to the library, not its users.
BINDING = re.compile(r"\bA?GPL|GNU (Affero )?General Public|\bSSPL|Server Side Public|\bBUSL|Business Source|Commons Clause|"
                     r"CC[- ]BY[- ]NC|non-?commercial|Proprietary", re.I)
LESSER = re.compile(r"\bLGPL|Lesser General|GNU Library", re.I)


def refused(licence: str | None) -> bool:
    """True when every choice the licence offers binds xnloom: "MIT OR GPL-2.0" leaves MIT, "GPL-3.0" and "MIT AND GPL-3.0"
    leave nothing. Read as an SPDX expression (AND before OR, brackets group); "/" and "or" also offer a choice, and words side
    by side, such as "GNU General Public License v3 (GPLv3)", count as one term."""
    if not licence:
        return False
    tokens = re.findall(r"\(|\)|/|[^\s()/]+", re.sub(r"Other\s*/\s*Proprietary", "Proprietary", licence, flags=re.I))
    pos = 0

    def peek() -> str:
        return tokens[pos] if pos < len(tokens) else ""

    def choice() -> bool:          # free when one side is free
        nonlocal pos
        free = every()
        while peek() == "/" or peek().upper() == "OR":
            pos += 1
            free = every() or free
        return free

    def every() -> bool:           # free when every part is free
        nonlocal pos
        free = term()
        while peek() and peek() not in (")", "/") and peek().upper() != "OR":
            if peek().upper() == "AND":
                pos += 1
            free = term() and free
        return free

    def term() -> bool:
        nonlocal pos
        if peek() == "(":
            pos += 1
            free = choice()
            if peek() == ")":
                pos += 1
            return free
        words = []
        while peek() and peek() not in ("(", ")", "/") and peek().upper() not in ("OR", "AND"):
            words.append(peek())
            pos += 1
        text = " ".join(words)
        return not (BINDING.search(text) and not LESSER.search(text))

    free = choice()
    while pos < len(tokens):       # what is left after an unmatched bracket counts as well
        pos += 1
        free = choice() and free
    return not free


def python(lib: Path):
    seen = set()
    for meta in sorted(lib.glob("lib*/python*/site-packages/*.dist-info/METADATA")):
        if meta.resolve() in seen:       # lib64 is often a link to lib
            continue
        seen.add(meta.resolve())
        fields = Parser().parsestr(meta.read_text(encoding="utf-8", errors="replace"), headersonly=True)
        classifiers = [c.rsplit("::", 1)[1].strip() for c in fields.get_all("Classifier") or () if c.startswith("License ::")]
        licence = fields.get("License-Expression") or (" OR ".join(classifiers) if classifiers else None) or ((fields.get("License") or "").strip().splitlines() or [""])[0][:80] or None
        yield fields.get("Name"), fields.get("Version"), licence

FILES = ("licen[sc]e*", "copying*", "notice*", "unlicense*")


def texts(folder: Path) -> list[str]:
    found = {p for pattern in FILES for p in folder.glob(pattern, case_sensitive=False) if p.is_file()}
    return [p.read_text(encoding="utf-8", errors="replace").strip() for p in sorted(found)]


# Reviewed workspace licences omitted from the published subpackages.
# A different ecosystem, release or declaration needs its own review.
SUPPLEMENTS = {
    ("npm", "qrcode-generator", "2.0.4", "MIT"): "qr",
    ("cargo", "alloc-stdlib", "0.3.0", "BSD-3-Clause"): "alloc",
    ("cargo", "dlopen2", "0.8.2", "MIT"): "dl",
    ("cargo", "dlopen2_derive", "0.4.3", "MIT"): "dl",
    ("cargo", "libappindicator-sys", "0.10.0", "Apache-2.0 OR MIT"): "indicator",
    ("cargo", "ratatui-termina", "0.1.0", "MIT"): "rat",
    ("cargo", "selectors", "0.41.0", "MPL-2.0"): "mpl",
    ("cargo", "tauri-plugin", "2.8.1", "Apache-2.0 OR MIT"): "tau",
    ("cargo", "vtparse", "0.6.2", "MIT"): "vt",
    ("cargo", "wezterm-input-types", "0.1.0", "MIT"): "vt",
}


def compiled(ecosystem, name, version, licence, folder):
    found = [text for text in texts(folder) if text]
    if not found and (key := SUPPLEMENTS.get((ecosystem, name, version, licence))):
        text = (Path(__file__).parent / "licences" / f"{key}.txt").read_text(encoding="utf-8").strip()
        if text:
            found.append(text)
    if not found:
        sys.exit(f"missing licence text for {ecosystem} {name} {version} ({licence})")
    return name, version, licence, found


def rust(project: Path):
    data = json.loads(subprocess.run(["cargo", "metadata", "--locked", "--format-version", "1", "--filter-platform", "x86_64-unknown-linux-gnu"],
                                     cwd=project, check=True, capture_output=True).stdout)
    for p in data["packages"]:
        if p["source"]:
            yield compiled("cargo", p["name"], p["version"], p["license"], Path(p["manifest_path"]).parent)


def javascript(ui: Path):
    for path, p in json.loads((ui / "package-lock.json").read_text(encoding="utf-8"))["packages"].items():
        if path and not p.get("dev"):
            yield compiled("npm", path.rpartition("node_modules/")[2], p["version"], p.get("license"), ui / path)


def main(source: Path, out: Path, projects: list[str]) -> None:
    parts = sorted({(name, version, licence, tuple(found)) for rows in (javascript(source / "ui"), *(rust(source / p) for p in projects))
                    for name, version, licence, found in rows}, key=lambda p: p[:2])
    if unknown := [f"{name} {version}" for name, version, licence, found in parts if not licence and not found]:
        sys.exit(f"no licence is given for: {', '.join(unknown)}")
    installed = list(python(Path(os.environ["XN_PYTHON_LIB"]))) if os.environ.get("XN_PYTHON_LIB") else []
    if binding := [f"{name} {version} ({licence})" for name, version, licence, *_ in (*parts, *installed) if refused(licence)]:
        sys.exit(f"these parts would bind xnloom to their licence: {', '.join(binding)}")
    users: dict[str, list[str]] = {}
    for name, version, _, found in parts:
        for text in found:
            users.setdefault(text, []).append(f"{name} {version}")
    with out.open("w", encoding="utf-8") as f:
        f.write("xnloom contains these parts. Their licence texts follow the list.\n\n")
        f.writelines(f"{name} {version}: {licence or 'see its text'}\n" for name, version, licence, _ in parts)
        for text, names in users.items():
            f.write(f"\n{'=' * 80}\n{', '.join(names)}\n\n{text}\n")
    print(f"{len(installed)} Python packages checked; {len(parts)} compiled parts, {len(users)} licence texts; without a text of their own: "
          f"{', '.join(f'{n} {v} ({licence})' for n, v, licence, found in parts if not found) or 'none'}")


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3:])
