"""Workspace checks and ranking stay the same when many lines in a file match."""
import json
from subprocess import CompletedProcess
from unittest.mock import Mock

import pytest

from xnloom.tools import code, files
from xnloom.tools.registry import ToolContext


def test_exact_search_in_a_linked_workspace_checks_both_names(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    workspace = tmp_path / "link"
    workspace.symlink_to(root, target_is_directory=True)
    (root / "open.py").write_text("room\n")
    (root / "alias.py").symlink_to("open.py")
    (root / ".env").write_text("room private\n")
    (root / "hidden.py").symlink_to(".env")
    (root / "secrets.json").symlink_to("open.py")
    (tmp_path / "other.py").write_text("room outside\n")
    (root / "outside.py").symlink_to(tmp_path / "other.py")
    assert files.search_files(ToolContext(workspace), "room") == {"matches": ["alias.py:1: room", "open.py:1: room"]}


def test_ripgrep_checks_interleaved_files_once_per_search(tmp_path, monkeypatch):
    def match(name, number):
        return json.dumps({"type": "match", "data": {"path": {"text": str(tmp_path / name)},
                                                     "line_number": number, "lines": {"text": "room\n"}}})

    for name in ("a.py", "b.py", "secrets.json"):
        (tmp_path / name).write_text("room\nroom\n")
    (tmp_path / "alias.py").symlink_to("secrets.json")
    names = ("a.py", "alias.py", "b.py")
    output = "\n".join(match(name, n) for n in (1, 2) for name in names)
    monkeypatch.setattr(code.shutil, "which", lambda _: "rg")
    monkeypatch.setattr(code.subprocess, "run", lambda *args, **kwargs: CompletedProcess(args, 0, stdout=output))
    checked = Mock(wraps=code.inside)
    monkeypatch.setattr(code, "inside", checked)
    rows = [(1, "room"), (2, "room")]
    assert code._keyword_hits(tmp_path, tmp_path, ["room"]) == {"a.py": rows, "b.py": rows}
    assert checked.call_count == len(names)
    (tmp_path / "b.py").unlink()
    (tmp_path / "b.py").symlink_to("secrets.json")
    assert code._keyword_hits(tmp_path, tmp_path, ["room"]) == {"a.py": rows}


@pytest.mark.parametrize("replacement", ["../outside.py", ".env", ".git/config", "too-large", "missing"])
def test_snippet_rechecks_the_file_after_ranking(tmp_path, monkeypatch, replacement):
    root = tmp_path / "project"
    root.mkdir()
    source = root / "source.py"
    source.write_text("room\n")
    monkeypatch.setattr(code, "MAX_FILE", 32)
    rank = code._by_words

    def change(*args):
        found = rank(*args)
        assert found[0]["path"] == "source.py"
        source.unlink()
        if replacement == "too-large":
            source.write_text("private " * 10)
        elif replacement != "missing":
            target = root / replacement
            target.parent.mkdir(exist_ok=True)
            target.write_text("private\n")
            source.symlink_to(replacement)
        return found

    monkeypatch.setattr(code, "_by_words", change)
    assert "private" not in str(code.search_code(ToolContext(root), "room"))


def test_word_windows_include_twenty_lines_and_break_ties_by_path(tmp_path, monkeypatch):
    monkeypatch.setattr(code.shutil, "which", lambda _: None)
    for name in ("z.py", "a.py"):
        (tmp_path / name).write_text("ROOM\n" * 20 + "space\n")
    # The second term first fits in the window starting at line 2.
    assert code._by_words(tmp_path, tmp_path, "room space", 6) == [
        {"path": "a.py", "line": 2, "score": 3.08},
        {"path": "z.py", "line": 2, "score": 3.08},
    ]
