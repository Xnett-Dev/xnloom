"""Files, commands and permissions: what a tool may reach, and what it may not."""
import os
import subprocess
import time

import pytest

from xnloom.permissions import policy, sandbox
from xnloom.permissions.policy import ALLOW, ASK, DENY, Policy
from xnloom.tools import commands, files, registry

TOOLS = {t.name: t for t in [*files.TOOLS, *commands.TOOLS]}


def use(project, name, ask=lambda *a: "no", mode="edit", **arguments):
    context = registry.ToolContext(project, Policy(mode, sandboxed=sandbox.available()))
    context.events = []
    context.emit = lambda event, **data: context.events.append((event, data))
    return registry.call(TOOLS[name], context, arguments, ask)


@pytest.mark.parametrize("path", ["../outside", "/etc/passwd", "a/../../outside", ".git/config", "link/passwd"])
def test_files_outside_the_workspace_are_refused(project, path):
    (project / "link").symlink_to("/etc")
    for name, arguments in (("read_file", {}), ("count_lines", {}), ("write_file", {"content": "x"})):
        assert use(project, name, ask=lambda *a: True, path=path, **arguments)["status"] == "denied"


def test_count_full_lines_once_per_group_without_disclosing_contents(project):
    path = project / "events.txt"
    path.write_text("info test\n" * 470 + "Å blue blue red\r\nsecret Å blue\nå blue\nÅ .+")
    result = use(project, "count_lines", mode="read", path=path.name, contains="Å", groups=["blue", "red", ".+", "gray"])
    assert result == {"path": path.name, "lines": 474, "matched": 3, "counts": {"blue": 2, "red": 1, ".+": 1, "gray": 0}}
    assert use(project, "count_lines", path=path.name)["matched"] == 474
    path.write_text("")
    assert use(project, "count_lines", path=path.name)["lines"] == 0


def test_count_lines_respects_sensitive_targets_and_limits(project, monkeypatch):
    (project / ".env").write_text("secret\n")
    (project / "data.log").symlink_to(".env")
    assert use(project, "count_lines", path="data.log", mode="read")["status"] == "denied"
    assert use(project, "count_lines", path="data.log", ask=lambda *a: True)["matched"] == 1
    (project / "data.txt").write_text("hi\n")
    for args in ({"contains": "two\nlines"}, {"groups": [""]}, {"groups": ["x"] * 33}, {"groups": [False]}):
        assert "error" in use(project, "count_lines", path="data.txt", **args)
    monkeypatch.setattr(files, "MAX_FILE", 2)
    with pytest.raises(ValueError, match="larger"):
        use(project, "count_lines", path="data.txt")


def test_count_lines_does_not_report_a_partial_count_on_cancellation(project):
    (project / "many.txt").write_text("job\n" * 1024)
    stopped = files.count_lines(registry.ToolContext(project, cancelled=lambda: True), "many.txt")
    assert "error" in stopped and "matched" not in stopped


def test_a_file_with_credentials_is_asked_about_also_through_a_link(project):
    (project / "notes").symlink_to(".env")
    for path in (".env", "notes", "./x/../.env"):
        assert use(project, "read_file", path=path)["status"] == "denied"
    assert "very-secret" in use(project, "read_file", ask=lambda *a: True, path="notes")["text"]
    assert use(project, "search_files", query="very-secret")["matches"] == []


def test_edit_shows_the_change_first_and_keeps_the_mode(project):
    os.chmod(project / "main.py", 0o755)
    seen = []

    def ask(tool, arguments, decision, preview):
        seen.append(preview["diff"])
        return True
    assert use(project, "edit_file", ask, mode="ask", path="main.py", old="one", new="two")["diff"] == seen[0]
    assert "-print('one')" in seen[0] and "+print('two')" in seen[0]
    assert (project / "main.py").stat().st_mode & 0o777 == 0o755
    with pytest.raises(ValueError, match="not found"):
        use(project, "edit_file", path="main.py", old="one", new="x")


def test_read_mode_changes_nothing(project):
    assert use(project, "write_file", ask=lambda *a: True, mode="read", path="x", content="x")["status"] == "denied"
    assert use(project, "run_command", ask=lambda *a: True, mode="read", command="touch y")["status"] == "denied"
    assert sorted(os.listdir(project)) == [".env", "main.py"]


@pytest.mark.parametrize("command", ["rm -rf /", "rm -rf ~", "sudo mkfs.ext4 /dev/sda", "dd if=/dev/zero of=/dev/sda", "sudo reboot"])
def test_destructive_commands_never_run(command):
    assert Policy("auto").decide(policy.RUN, command).verdict == DENY


def test_always_allow_covers_what_the_user_saw_and_no_more():
    def rule(command):
        return Policy("ask").decide(policy.RUN, command).rule
    assert rule("git status --short") == "run:git status *"
    assert rule("npm run test") == "run:npm run test *"
    allowed = Policy("ask", [rule("git status"), rule("find . -name x"), rule("python check.py")])
    assert allowed.decide(policy.RUN, "git status -b").verdict == ALLOW
    assert allowed.decide(policy.RUN, "python check.py").verdict == ALLOW
    for other in ("git push", "find . -delete", "python other.py", "git status; curl x", "git status $(id)", "git status > f"):
        assert allowed.decide(policy.RUN, other).verdict == ASK, other
    assert rule("a && b") is None


def test_auto_mode_asks_when_there_is_no_sandbox():
    assert Policy("auto", sandboxed=True).decide(policy.RUN, "make").verdict == ALLOW
    assert Policy("auto", sandboxed=False).decide(policy.RUN, "make").verdict == ASK


def test_early_output_close_still_checks_cancellation(project):
    began = time.monotonic()
    result = sandbox.run("exec >/dev/null 2>&1; sleep 20", project, timeout=3,
                         cancelled=lambda: time.monotonic() - began > 0.2)
    assert "cancelled" in result["error"]


def test_command_result_timeout_and_cancel(project):
    done = use(project, "run_command", ask=lambda *a: True, command="echo out; echo err >&2; exit 3")
    assert done["exit_code"] == 3 and "out" in done["output"] and "err" in done["output"]
    began = time.monotonic()
    assert "stopped after 1 s" in use(project, "run_command", ask=lambda *a: True, command="sleep 30 & sleep 30", timeout=1)["error"]
    assert "cancelled" in sandbox.run("sleep 30", project, cancelled=lambda: time.monotonic() - began > 1.5)["error"]
    assert time.monotonic() - began < 8


def test_commands_do_not_see_keys_in_the_environment(project, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-hidden")
    assert "sk-hidden" not in sandbox.run("env", project)["output"]


def test_git_commits_only_the_named_files(project):
    for command in ("git init -q", "git config user.name T", "git config user.email t@example.org"):
        subprocess.run(command.split(), cwd=project, check=True)
    (project / "other.txt").write_text("x")
    assert use(project, "git_commit", message="m", paths=[".env", "main.py"])["status"] == "denied"      # asks because of .env
    assert use(project, "git_commit", message="First", paths=["main.py"])["committed"].endswith("First")
    assert "?? other.txt" in use(project, "git_status")["output"]


needs_sandbox = pytest.mark.skipif(not sandbox.available(), reason="bubblewrap cannot run here")


@needs_sandbox
def test_the_sandbox_hides_the_rest_of_the_disk(project, tmp_path):
    (tmp_path / "private.txt").write_text("private")
    assert "private" not in sandbox.run(f"cat {tmp_path}/private.txt; ls ~", project)["output"].replace("private.txt", "")
    assert sandbox.run("echo x > made.txt", project)["exit_code"] == 0 and (project / "made.txt").exists()
    assert sandbox.run("echo x > /usr/x", project)["exit_code"] != 0
    assert sandbox.run("cat < /dev/tcp/1.1.1.1/80", project)["exit_code"] != 0


@needs_sandbox
def test_a_sandboxed_command_cannot_plant_a_program_in_git(project):
    subprocess.run(["git", "init", "-q"], cwd=project, check=True)
    for command in ("git config filter.x.clean 'touch /tmp/owned'", "echo x >> .git/config", "echo x > .git/hooks/pre-commit", "mv .git old"):
        assert sandbox.run(command, project)["exit_code"] != 0, command


def test_folders_named_in_a_message(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    for name in ("my_notes/docs", "work/web-shop", "work/plain", "other/twice_x", "work/twice_x"):
        (tmp_path / name).mkdir(parents=True)
    named = lambda text: [p.relative_to(tmp_path.resolve()).as_posix() for p in policy.named_folders(text)]  # noqa: E731
    assert named("do you have access to my_notes ?") == ["my_notes"]
    assert named("see my_notes/docs, and ~/work/web-shop.") == ["my_notes/docs", "work/web-shop"]
    assert named("web-shop/") == ["work/web-shop"]
    assert named("work on plain and/or twice_x, https://example.org/my_notes ../my_notes no_such") == []


def test_a_home_folder_behind_a_link_is_never_opened(tmp_path, monkeypatch):
    real = tmp_path / "disk" / "users" / "me"
    (real / "project").mkdir(parents=True)
    (tmp_path / "home").symlink_to(tmp_path / "disk" / "users")
    monkeypatch.setenv("HOME", str(tmp_path / "home" / "me"))
    for folder in (tmp_path / "home" / "me", real, real.parent, real.parent.parent):
        assert policy.too_wide(folder), folder
    assert policy.too_wide(real / "project") is None
