"""The tools that help a model find its way in a project: the outline, search by meaning or words, and the checkers."""
import os
from pathlib import Path

import pytest

from xnloom.permissions import sandbox
from xnloom.permissions.policy import Policy
from xnloom.providers.embeddings import embed
from xnloom.tools import code, project, registry

TOOLS = {t.name: t for t in code.TOOLS}


def write(root: Path, files: dict) -> Path:
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)
    return root


def use(root, name, ask=lambda *a: "no", mode="edit", context=None, **arguments):
    context = context or registry.ToolContext(root, Policy(mode, sandboxed=sandbox.available()))
    return registry.call(TOOLS[name], context, arguments, ask)


SHOP = {
    "shop/__init__.py": "",
    "shop/money.py": "RATE = 0.25\n\n\ndef to_cents(amount):\n    return round(amount * 100)\n\n\nclass Ledger(Base):\n    def book(self, line):\n"
                     "        pass\n\n    def _hidden(self):\n        pass\n",
    "shop/cart.py": "from shop.money import to_cents\n\n\ndef total(items, *rest, flag=False, **more):\n    return sum(to_cents(i) for i in items)\n",
    "shop/report.py": "from shop.money import to_cents, Ledger\n\n\nasync def daily(rows):\n    return [to_cents(r) for r in rows]\n",
    "web/app.ts": "export function priceOf(x: number) { return x }\nexport const roundUp = (x: number) => Math.ceil(x)\n"
                  "export interface Price { amount: number }\nclass Basket {}\n",
    "tool/main.go": "package main\n\nfunc main() {}\n\ntype Server struct{}\n\nfunc (s *Server) Start() error { return nil }\n",
    "lib/src/lib.rs": "pub struct Parser;\n\nimpl Parser {\n    pub fn parse(&self) {}\n}\n\npub fn helper() {}\n",
    "tests/test_cart.py": "from shop.cart import total\n\n\ndef test_total():\n    assert total([1]) == 100\n",
    "node_modules/pkg/index.js": "function hidden() {}\n",
    ".env": "TOKEN=very-secret\n",
}


def test_the_outline_has_the_definitions_and_puts_the_most_used_first(tmp_path):
    root = write(tmp_path, SHOP)
    found = use(root, "repo_map")
    text = found["map"]
    assert "      4 def to_cents(amount)" in text and "class Ledger(Base): book" in text and "_hidden" not in text
    assert "def total(items, *rest, flag, **more)" in text and "async def daily(rows)" in text and "RATE" in text
    assert "export function priceOf" in text and "export interface Price" in text and "export const roundUp" in text
    assert "func (s *Server) Start() error" in text and "pub struct Parser" in text and "impl Parser" in text
    assert "node_modules" not in text and ".env" not in text and "shop/__init__.py" in text
    lines = [line for line in text.splitlines() if not line.startswith(" ")]
    assert lines[0].startswith("shop/money.py")              # used by two other files
    assert lines.index(next(n for n in lines if n.startswith("tests/"))) > lines.index(next(n for n in lines if n.startswith("shop/cart.py")))
    assert found["files"] == found["shown"] == 8 and found["method"] in ("ast and patterns", "ctags")


def test_the_outline_keeps_to_its_budget_and_to_the_folder(tmp_path):
    files = {f"pkg/module{i}.py": "".join(f"def function_{i}_{n}(a, b):\n    pass\n\n\n" for n in range(30)) for i in range(40)}
    root = write(tmp_path, files)
    small = use(root, "repo_map", budget=300)
    assert len(small["map"]) <= 300 * code.CHARS_PER_TOKEN and small["shown"] < 40 and "did not fit" in small["note"]
    focused = use(root, "repo_map", budget=300, focus="function_17_3")
    assert focused["map"].startswith("pkg/module17.py")
    assert use(root, "repo_map", path="../")["status"] == "denied"


def test_a_link_that_leads_out_is_not_shown(tmp_path):
    outside = write(tmp_path / "outside", {"secret.py": "def leaked():\n    pass\n"})
    root = write(tmp_path / "project", {"a.py": "def mine():\n    pass\n"})
    (root / "b.py").symlink_to(outside / "secret.py")
    assert "leaked" not in use(root, "repo_map")["map"]
    assert "leaked" not in str(use(root, "search_code", query="leaked secret"))


def test_a_file_that_does_not_parse_is_still_listed(tmp_path):
    root = write(tmp_path, {"broken.py": "def x(:\n", "ok.py": "def fine():\n    pass\n"})
    assert "(does not parse as Python)" in use(root, "repo_map")["map"]


def test_search_by_words_finds_code_by_its_parts_of_names(tmp_path):
    root = write(tmp_path, {**SHOP, "shop/shipping.py": "def delivery_estimate(order):\n    return 3\n",
                            "docs/notes.md": "Nothing about it here.\n"})
    found = use(root, "search_code", query="where is the delivery estimated")
    assert found["method"] == "words" and "no embedding model" in found["note"]
    assert found["results"][0]["where"] == "shop/shipping.py:1" and "def delivery_estimate" in found["results"][0]["text"]
    cents = use(root, "search_code", query="convert an amount to cents", count=2)
    assert cents["results"][0]["where"].startswith("shop/money.py") and len(cents["results"]) <= 2
    assert "very-secret" not in str(use(root, "search_code", query="TOKEN secret"))
    assert use(root, "search_code", query="zebra giraffe")["results"] == []


def test_search_by_words_works_without_ripgrep(tmp_path, monkeypatch):
    root = write(tmp_path, {"a.py": "def delivery_estimate(order):\n    return 3\n"})
    real = code.shutil.which
    monkeypatch.setattr(code.shutil, "which", lambda name: None if name == "rg" else real(name))
    assert use(root, "search_code", query="delivery estimate")["results"][0]["where"] == "a.py:1"


def test_search_by_meaning_indexes_only_what_changed(tmp_path, model):
    root = write(tmp_path / "project", {"garage.py": "def park_the_volvo():\n    pass\n", "kitchen.py": "def cook_dinner():\n    pass\n"})
    calls = []

    def vectors(texts):
        calls.append(len(texts))
        return embed(model.url, "embedder", texts)
    context = registry.ToolContext(root, Policy("edit"), embed=vectors, embed_model="test/embedder", index=tmp_path / "index.db")
    found = use(root, "search_code", context=context, query="pizza", count=1)
    assert found["method"] == "meaning" and found["results"][0]["where"] == "kitchen.py:1" and "by meaning" in found["note"]
    assert use(root, "search_code", context=context, query="a car")["results"][0]["where"] == "garage.py:1"
    indexed = sum(calls)
    use(root, "search_code", context=context, query="a car")
    assert sum(calls) == indexed + 1                         # only the query: nothing changed
    (root / "garage.py").write_text("def park_the_bicycle():\n    pass\n\n\ndef eat():\n    pass\n")
    os.utime(root / "garage.py", (1, 1))
    use(root, "search_code", context=context, query="a car")
    assert sum(calls) == indexed + 3                         # the changed file and the query
    (root / "kitchen.py").unlink()
    assert all(not r["where"].startswith("kitchen") for r in use(root, "search_code", context=context, query="pizza")["results"])


def test_search_by_meaning_falls_back_to_words_and_says_why(tmp_path):
    root = write(tmp_path / "project", {"a.py": "def delivery_estimate(order):\n    return 3\n"})

    def broken(texts):
        raise RuntimeError("the embedding server is down")
    context = registry.ToolContext(root, Policy("edit"), embed=broken, embed_model="x/y", index=tmp_path / "index.db")
    found = use(root, "search_code", context=context, query="delivery estimate")
    assert found["method"] == "words" and "the embedding server is down" in found["note"] and found["results"][0]["where"] == "a.py:1"


def test_diagnostics_without_a_checker_finds_what_does_not_parse(tmp_path, monkeypatch):
    monkeypatch.setattr(project, "checkers", lambda root: [])
    root = write(tmp_path, {"a.py": "def x(:\n    pass\n", "pkg/b.py": "ok = 1\n"})
    asked = []
    found = use(root, "diagnostics", ask=lambda *a: asked.append(a) or True, mode="ask")
    assert not asked                     # nothing runs, so nothing is asked
    assert found["checked_with"] == ["Python syntax"] and found["findings"][0].startswith("a.py:1:") and "No checker" in found["note"]
    assert use(root, "diagnostics", path="pkg")["findings"] == []


def test_diagnostics_asks_for_exactly_the_commands_it_runs(tmp_path, monkeypatch):
    monkeypatch.setattr(project, "checkers", lambda root: [project.Checker("fake", "printf 'a.py:3:5: E1 bad thing\\n'", "ruff")])
    root = write(tmp_path, {"a.py": "x = 1\n"})
    asked = []
    found = use(root, "diagnostics", ask=lambda tool, arguments, decision, preview: asked.append(arguments) or True, mode="ask")
    assert asked == [{"commands": ["printf 'a.py:3:5: E1 bad thing\\n'"]}]
    assert found == {"checked_with": ["fake"], "findings": ["a.py:3:5: E1 bad thing"], "count": 1}
    assert use(root, "diagnostics", mode="read")["status"] == "denied"
    assert use(root, "diagnostics", ask=lambda *a: "no", mode="ask")["status"] == "denied"
    assert "commands" in registry.check(TOOLS["diagnostics"], {"commands": ["rm -rf ."]})


@pytest.mark.parametrize(("kind", "output", "wanted"), [
    ("ruff", "src/a.py:1:8: F401 [*] `os` imported but unused\nFound 1 error.\n", ["src/a.py:1:8: F401 [*] `os` imported but unused"]),
    ("mypy", "a.py:3:5: error: Incompatible types in assignment  [assignment]\n", ["a.py:3:5: error: Incompatible types in assignment [assignment]"]),
    ("tsc", "src/x.ts(3,5): error TS2322: Type 'string' is not assignable to type 'number'.\n",
     ["src/x.ts:3:5: error TS2322: Type 'string' is not assignable to type 'number'."]),
    ("go", "# demo\n./main.go:5:2: fmt.Printf format %d has arg x of wrong type string\n", ["main.go:5:2: fmt.Printf format %d has arg x of wrong type string"]),
    ("cargo", "src/main.rs:2:9: warning: unused variable: `x`\nerror: could not compile\n", ["src/main.rs:2:9: warning: unused variable: `x`"]),
])
def test_what_each_checker_says_becomes_file_line_message(kind, output, wanted, tmp_path):
    assert project.parse(kind, output, tmp_path) == wanted


def test_pyright_errors_only(tmp_path):
    output = ('{"generalDiagnostics": [{"file": "%s/a.py", "severity": "error", "message": "\\"x\\" is not defined", "rule": "reportUndefinedVariable",'
              ' "range": {"start": {"line": 2, "character": 4}}}, {"file": "%s/a.py", "severity": "warning", "message": "w", '
              '"range": {"start": {"line": 0, "character": 0}}}]}') % (tmp_path, tmp_path)
    assert project.parse("pyright", output, tmp_path) == ['a.py:3:5: "x" is not defined (reportUndefinedVariable)']


def test_only_probe_pytest_if_it_can_change_the_command(tmp_path, monkeypatch):
    probes = []
    monkeypatch.setattr(project, "_pytest_present", lambda root, python: probes.append(python) or False)
    root = write(tmp_path / "unit", {"tests/__init__.py": "", "tests/test_a.py": ""})
    assert project.test_command(root) == "python3 -m unittest"
    assert probes == []
    (root / "pytest.ini").write_text("[pytest]\n")
    assert project.test_command(root) == "python3 -m unittest"
    assert probes == ["python3"]


def test_the_test_command_of_a_project(tmp_path, monkeypatch):
    monkeypatch.setattr(project, "_pytest_present", lambda root, python: False)
    assert project.test_command(write(tmp_path / "none", {"a.py": "x = 1\n"})) is None
    assert project.test_command(write(tmp_path / "unit", {"a.py": "", "tests/__init__.py": "", "tests/test_a.py": ""})) == "python3 -m unittest"
    # unittest by itself finds only test*.py: other names need their pattern, or no test runs at all
    assert project.test_command(write(tmp_path / "trail", {"calc.py": "", "calc_test.py": ""})) == "python3 -m unittest discover -p '*_test.py'"
    both = write(tmp_path / "both", {"a.py": "", "a_test.py": "", "test_b.py": ""})
    assert project.test_command(both) == "python3 -m unittest discover -p '*test*.py'"
    named = write(tmp_path / "named", {"a.py": "", "AGENTS.md": "Tests: `.venv/bin/ruff check src && .venv/bin/python -m pytest -q tests`\n"})
    assert project.test_command(named) == ".venv/bin/python -m pytest -q tests"
    readme = write(tmp_path / "readme", {"README.md": "Run it:\n```\n$ make run\n$ cargo test --workspace   # all\n```\nand `rm -rf /`\n"})
    assert project.test_command(readme) == "cargo test --workspace"
    assert project.test_command(write(tmp_path / "prose", {"README.md": "We use pytest. Run `echo pytest; rm x`.\n"})) is None
    npm = write(tmp_path / "npm", {"package.json": '{"scripts": {"test": "vitest run"}}'})
    assert project.test_command(npm) is None                  # nothing is installed, so it could not run
    (npm / "node_modules").mkdir()
    assert project.test_command(npm) == "npm test"
    assert project.test_command(write(tmp_path / "npm0", {"package.json": '{"scripts": {"test": "echo \\"Error: no test specified\\" && exit 1"}}',
                                                         "node_modules/.keep": ""})) is None
    monkeypatch.setattr(project, "_pytest_present", lambda root, python: True)
    assert project.test_command(write(tmp_path / "py", {"pyproject.toml": "[tool.pytest.ini_options]\n", "tests/test_a.py": ""})) == "python3 -m pytest -q"
    venv = write(tmp_path / "venv", {"conftest.py": "", "test_a.py": "", ".venv/bin/python": ""})
    assert project.test_command(venv) == ".venv/bin/python -m pytest -q"
