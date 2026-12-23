"""What a person does in an open folder, over HTTP: files, Git, undo, a terminal, and going on after a stop."""
import base64
import json
import subprocess
import time
from pathlib import Path

from conftest import BASE, last_text, wait


def running(command):
    """Whether a process with this command line is alive (read from /proc, so it needs no pgrep)."""
    for cmdline in Path("/proc").glob("[0-9]*/cmdline"):
        try:
            if cmdline.read_bytes().replace(b"\0", b" ").strip() == command.encode():
                return True
        except OSError:      # it ended while we looked
            pass
    return False


def opened(server, project, mode="auto"):
    return server.ok("POST", "/workspaces", json={"path": str(project), "mode": mode})["id"]


def steps(*calls):
    """A model that makes these tool calls in turn, then answers."""
    def answer(request):
        done = sum(m["role"] == "tool" for m in request["messages"])
        return calls[done] if done < len(calls) else "finished"
    return answer


def write(path, content):
    return {"tool": "write_file", "arguments": {"path": path, "content": content}}


def run(server, workspace, text="go"):
    session = server.ok("POST", "/sessions", json={"workspace_id": workspace})["id"]
    _, task = server.say(text, session)
    return session, task, server.events(task)


def test_files_are_listed_read_and_saved(server, project):
    (project / "sub").mkdir()
    (project / "sub" / "a b.txt").write_text("hei\r\n")
    (project / "out").symlink_to("/etc")
    (project / "logo.png").write_bytes(b"\x89PNG")
    (project / "old.txt").write_bytes("blåbær".encode("latin-1"))
    files = f"/workspaces/{opened(server, project)}"
    rows = {e["name"]: e for e in server.ok("GET", f"{files}/files")["entries"]}
    assert rows["sub"]["kind"] == "folder" and rows["out"]["kind"] == "closed" and rows["main.py"]["kind"] == "file"
    assert server.ok("GET", f"{files}/files?path=sub")["entries"][0]["path"] == "sub/a b.txt"
    assert server.ok("GET", f"{files}/files?q=sub b")["files"] == ["sub/a b.txt"]
    assert base64.b64decode(server.ok("GET", f"{files}/file?path=logo.png")["data"]) == b"\x89PNG"
    assert "UTF-8" in server.ok("GET", f"{files}/file?path=old.txt")["why"]
    for path in ("../x", "out/passwd", ".git/config", "/etc/passwd"):
        server.ok("GET", f"{files}/file?path={path}", expect=(403,))
    server.ok("GET", f"{files}/file?path=none", expect=(404,))
    file = server.ok("GET", f"{files}/file?path=sub/a b.txt")
    saved = server.ok("PUT", f"{files}/file", json={"path": file["path"], "text": file["text"] + "på\r\n", "version": file["version"]})
    assert (project / "sub" / "a b.txt").read_bytes() == "hei\r\npå\r\n".encode()
    (project / "sub" / "a b.txt").write_text("someone else")
    assert server.ok("PUT", f"{files}/file", json={"path": file["path"], "text": "mine", "version": saved["version"]}, expect=(409,))["error"]["code"] == "conflict"
    server.ok("PUT", f"{files}/file", json={"path": "main.py", "text": "mine"}, expect=(409,))        # a new file never replaces one
    server.ok("PUT", f"{files}/file", json={"path": "new/one.txt", "text": ""})
    assert (project / "new" / "one.txt").read_text() == ""
    server.ok("PUT", f"{files}/file", json={"path": "../x", "text": ""}, expect=(403,))


def test_git_shows_what_is_not_committed(server, project):
    workspace = f"/workspaces/{opened(server, project)}"
    assert server.ok("GET", f"{workspace}/git") == {"repository": False}

    def git(*a):
        subprocess.run(["git", "-c", "user.name=A", "-c", "user.email=a@example.org", *a], cwd=project, check=True, capture_output=True)
    git("init", "-b", "main")
    git("config", "user.name", "A")
    git("config", "user.email", "a@example.org")
    assert "+print('one')" in server.ok("GET", f"{workspace}/git/diff?path=main.py")["diff"]
    git("add", ".")
    git("commit", "-m", "first")
    (project / "main.py").write_text("print('two')\n")
    (project / "new file.txt").write_text("x\n")
    found = server.ok("GET", f"{workspace}/git")
    assert found["branch"] == "main" and found["log"][0]["title"] == "first"
    assert [(f["path"], f["state"]) for f in found["files"]] == [("main.py", "changed"), ("new file.txt", "new")]
    assert "-print('one')" in server.ok("GET", f"{workspace}/git/diff?path=main.py")["diff"]
    assert "+x" in server.ok("GET", f"{workspace}/git/diff?path=new file.txt")["diff"]
    server.ok("GET", f"{workspace}/git/diff?path=../x", expect=(403,))
    assert "second" in server.ok("POST", f"{workspace}/git/commit", json={"message": "second", "paths": ["main.py"]})["committed"]
    assert [f["path"] for f in server.ok("GET", f"{workspace}/git")["files"]] == ["new file.txt"]
    server.ok("POST", f"{workspace}/git/commit", json={"message": " ", "paths": ["new file.txt"]}, expect=(400,))


def test_a_repository_cannot_start_programs_or_lead_out(server, project, tmp_path, monkeypatch):
    from xnloom.permissions import sandbox
    ran = tmp_path / "ran"
    subprocess.run(["git", "init", "-b", "main"], cwd=tmp_path, check=True, capture_output=True)       # the folder is inside a larger repository
    (tmp_path / "outside.txt").write_text("private\n")
    workspace = f"/workspaces/{opened(server, project)}"
    server.ok("GET", f"{workspace}/git/diff?path=:(top)outside.txt", expect=(404,))
    (project / ".gitattributes").write_text("* filter=x\n")
    subprocess.run(["git", "config", "filter.x.clean", f"sh -c 'touch {ran}; cat'"], cwd=project, check=True)
    subprocess.run(["git", "config", "diff.external", f"touch {ran}"], cwd=project, check=True)
    monkeypatch.setattr(sandbox, "available", lambda: False)
    assert "filter.x.clean" in server.ok("GET", f"{workspace}/git", expect=(409,))["error"]["message"]
    server.ok("POST", f"{workspace}/git/commit", json={"message": "x", "paths": ["main.py"]}, expect=(409,))
    assert not ran.exists()


def test_what_a_task_changed_is_shown_and_put_back(server, model, project):
    model.answer = steps(write("main.py", "print('two')\n"), write("main.py", "print('three')\n"), write("new.txt", "new\n"))
    workspace = opened(server, project)
    session, task, _ = run(server, workspace)
    rows = {r["path"]: r for r in server.ok("GET", f"/tasks/{task}/changes")["changes"]}
    assert "-print('one')" in rows["main.py"]["diff"] and "two" not in rows["main.py"]["diff"]      # from before the task to after it
    assert rows["new.txt"]["created"] and (rows["main.py"]["added"], rows["main.py"]["removed"]) == (1, 1) and "before" not in rows["main.py"]
    (project / "new.txt").write_text("the user wrote here\n")
    assert server.ok("POST", f"/tasks/{task}/undo", json={}, expect=(409,))["error"]["code"] == "conflict"
    assert (project / "main.py").read_text() == "print('three')\n"       # all or nothing
    server.ok("POST", f"/tasks/{task}/undo", json={"paths": ["nope"]}, expect=(404,))
    done = server.ok("POST", f"/tasks/{task}/undo", json={"paths": ["main.py"]})["changes"]
    assert (project / "main.py").read_text() == "print('one')\n" and {r["path"]: r["state"] for r in done} == {"main.py": "undone", "new.txt": "changed since"}
    server.ok("POST", f"/tasks/{task}/undo", json={"paths": ["main.py"]}, expect=(409,))
    (project / "new.txt").write_text("new\n")
    server.ok("POST", f"/tasks/{task}/undo", json={"paths": ["new.txt"]})
    assert not (project / "new.txt").exists()
    model.answer = lambda r: "ok"
    server.events(server.say("go on", session)[1])
    assert "main.py, new.txt" in json.dumps(model.requests[-1]["messages"])      # the model is told


def test_a_file_that_is_not_utf8_is_left_alone(server, model, project):
    (project / "old.txt").write_bytes("blåbær".encode("latin-1"))
    model.answer = steps({"tool": "edit_file", "arguments": {"path": "old.txt", "old": "bl", "new": "x"}})
    _, _, events = run(server, opened(server, project))
    assert "UTF-8" in next(e for e in events if e["type"] == "tool_finished")["data"]["output"]
    assert (project / "old.txt").read_bytes() == "blåbær".encode("latin-1")


def test_a_plan_is_shown_and_kept(server, model, project):
    plan = [{"text": "look", "status": "done"}, {"text": "change", "status": "active"}]
    model.answer = steps({"tool": "update_plan", "arguments": {"steps": plan}}, {"tool": "update_plan", "arguments": {"steps": [{"text": "x", "status": "soon"}]}})
    _, task, events = run(server, opened(server, project))
    assert [e["data"]["steps"] for e in events if e["type"] == "plan"] == [plan]
    assert server.ok("GET", f"/tasks/{task}")["details"]["plan"] == plan


def test_a_stopped_run_can_go_on(server, model, project, harness):
    calls = [{"tool": "run_command", "arguments": {"command": "echo from-the-$((1+1))-tool [x]"}}]
    model.answer = lambda r: calls[0] if r["messages"][-1]["role"] == "user" else ["word "] * 200
    model.delay = 0.05
    workspace = opened(server, project)
    session = server.ok("POST", "/sessions", json={"workspace_id": workspace})["id"]
    _, task = server.say("build it", session)
    came = server.events(task, until=("delta", "approval"))[-1]
    if came["type"] == "approval":     # no sandbox here (as in many containers), so the command is asked about first
        server.ok("POST", f"/approvals/{came['data']['approval']['id']}", json={"decision": "allow"})
        server.events(task, after=came["seq"], until="delta")
    assert [t["id"] for t in server.ok("GET", "/tasks")["tasks"]] == [task]
    server.ok("POST", f"/tasks/{task}/cancel", json={})
    assert wait(harness, task)["status"] == "cancelled" and server.ok("GET", "/tasks") == {"tasks": []}
    model.answer = lambda r: "going on"
    server.events(server.say("continue", session)[1])
    told = model.requests[-1]["messages"][-2]
    assert told["role"] == "assistant" and "word " in told["content"] and "run_command" in told["content"] and last_text(model.requests[-1]) == "continue"
    assert "from-the-2-tool" not in told["content"] and "[x]" not in told["content"]     # what a tool gave is never told as the harness's own word


def test_a_terminal_is_the_users_own_shell(server, project, monkeypatch):
    monkeypatch.setenv("SHELL", "/bin/sh")
    assert "terminal" in server.ok("GET", "/info")["capabilities"]
    made = server.ok("POST", f"/workspaces/{opened(server, project)}/terminals", json={"columns": 100, "rows": 30})

    def shown(until, after=0):
        text, at = b"", after
        with server.stream("GET", f"{BASE}/terminals/{made['id']}/output", params={"after": after}, timeout=20) as response:
            for line in response.iter_lines():
                if line.startswith("data: "):
                    row = json.loads(line[6:])
                    text, at = text + base64.b64decode(row.get("data", "")), row.get("at", at)
                    if until in text or "exit_code" in row:
                        return text.decode(), at, row
        raise AssertionError(text)
    server.ok("POST", f"/terminals/{made['id']}", json={"text": "stty size; pwd; test -t 0 && echo tty-$((40+2))\n"})
    text, at, _ = shown(b"tty-42")
    assert "30 100" in text and str(project.resolve()) in text
    server.ok("POST", f"/terminals/{made['id']}", json={"columns": 50, "rows": 10, "text": "stty size; echo size-$((1+1))\n"})
    again, _, _ = shown(b"size-2", at)
    assert "10 50" in again and "tty-42" not in again       # a window that comes back reads on
    server.ok("POST", f"/terminals/{made['id']}", json={"text": "sleep 100 & exit 3\n"})
    assert shown(b"never", at)[2]["exit_code"] == 3
    server.ok("DELETE", f"/terminals/{made['id']}")
    server.ok("GET", f"/terminals/{made['id']}/output", expect=(404,))
    other = server.ok("POST", "/workspaces/" + server.ok("GET", "/workspaces")["workspaces"][0]["id"] + "/terminals", json={})
    server.ok("POST", f"/terminals/{other['id']}", json={"text": "sleep 987\n"})
    time.sleep(0.3)
    assert running("sleep 987")
    server.ok("DELETE", f"/terminals/{other['id']}")
    time.sleep(0.2)
    assert not running("sleep 987")


def test_no_terminal_for_a_server_others_can_reach(harness):
    from starlette.testclient import TestClient

    from xnloom.server.app import create_app
    client = TestClient(create_app(harness, "t"), headers={"Authorization": "Bearer t"}, client=("127.0.0.1", 50000))
    assert "terminal" not in client.get(BASE + "/info").json()["capabilities"]
    assert client.get(BASE + "/terminals").status_code == 404
