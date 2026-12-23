"""Memory, skills, routing and stored data."""
import io
import json
import sqlite3
import zipfile

import pytest

from xnloom import config
from xnloom.memory.engine import Memory, MemoryRefused, requests_save
from xnloom.routing import router
from xnloom.sessions.store import Store
from xnloom.skills.engine import SkillError
from xnloom.skills.library import Library


@pytest.fixture
def store(tmp_path):
    found = Store(tmp_path / "data" / "x.db")
    yield found
    found.close()


def test_memory_stays_in_its_scope(store):
    memory = Memory(store)
    memory.save("user", "", "language", "Prefers Norwegian")
    memory.save("workspace", "w1", "database", "Uses PostgreSQL 16")
    memory.save("workspace", "w2", "database", "Uses SQLite")
    assert [r["content"] for r in memory.search("database", {"workspace": "w1"})] == ["Uses PostgreSQL 16"]
    assert memory.search("database", {}) == []
    text, used = memory.for_prompt("which database?", {"workspace": "w1"})
    assert "PostgreSQL" in text and "SQLite" not in text and len(used) == 2


def test_request_to_save_a_fact_is_distinct_from_lookup_and_one_off_reminders():
    assert requests_save("Husk til senere at jeg bruker Helix.")
    assert requests_save("Please remember that my editor is Helix.")
    for text in ("Do you remember my editor?", "Remember to run tests.", "Husk å teste.", "Remember my password.",
                 "Remember this for this chat only.", "Husk dette kun i denne samtalen.", "Remember this but do not save it."):
        assert not requests_save(text)


def test_memory_confirmation_needs_a_save_and_the_next_session_can_recall_it(server, model):
    replies = iter(["I've saved your preference.", {"tool": "remember", "arguments": {"key": "editor", "content": "Uses Helix"}},
                    "Saved.", "Helix"])
    model.answer = lambda r: next(replies)
    events = server.events(server.say("Remember this for later sessions: my editor is Helix.")[1])
    assert [e["data"]["check"] for e in events if e["type"] == "answer_check"] == ["memory"]
    assert sum(e["type"] == "memory_saved" for e in events) == 1
    assert events[-1]["data"]["answer"] == "Saved."
    server.events(server.say("Which editor do I use?")[1])
    assert "Uses Helix" in model.requests[-1]["messages"][0]["content"]


def test_missing_or_refused_save_cannot_be_confirmed(server, model):
    model.answer = lambda r: "Saved."
    events = server.events(server.say("Husk at jeg liker te.")[1])
    assert len(model.requests) == 2 and "No fact was saved" in events[-1]["data"]["answer"]
    replies = iter([{"tool": "remember", "arguments": {"key": "drink", "content": ""}}, "Saved."])
    model.answer = lambda r: next(replies)
    events = server.events(server.say("Remember that I like tea.")[1])
    assert len(model.requests) == 4 and "No fact was saved" in events[-1]["data"]["answer"]
    assert not server.ok("GET", "/memory")["memory"]


def test_memory_off_hides_tools_and_does_not_retry(server, model):
    session = server.ok("POST", "/sessions", json={})["id"]
    server.ok("PATCH", f"/sessions/{session}", json={"settings": {"memory": False}})
    model.answer = lambda r: "Saved."
    events = server.events(server.say("Remember that I like tea.", session)[1])
    assert len(model.requests) == 1 and "No fact was saved" in events[-1]["data"]["answer"]
    assert not {"search_memory", "remember"} & {t["function"]["name"] for t in model.requests[-1]["tools"]}


def test_memory_replaces_updates_and_refuses_secrets(store):
    memory = Memory(store)
    first = memory.save("user", "", "editor", "Uses Vim")
    assert memory.save("user", "", "editor", "Uses Helix")["id"] == first["id"]
    assert [r["content"] for r in memory.search("vim helix", {})] == ["Uses Helix"]
    for secret in ("password: hunter2hunter2", "sk-abcdefghijklmnopqrstuv", "-----BEGIN RSA PRIVATE KEY-----"):
        with pytest.raises(MemoryRefused):
            memory.save("user", "", "x", secret)
    copy = memory.all()
    memory.delete(first["id"])
    assert memory.search("helix", {}) == [] and memory.load([*copy, {"key": ""}, "x"])["saved"] == 1
    assert memory.search("helix", {})


def test_memory_by_meaning_and_without_the_embedding_server(store, model):
    from xnloom.providers.base import ProviderError
    from xnloom.providers.embeddings import embed
    memory = Memory(store, lambda texts: embed(model.url, "e", texts), "test/e")
    memory.save("user", "", "volvo", "Drives a Volvo")
    memory.save("user", "", "meal", "Likes pizza")
    assert [r["key"] for r in memory.search("which vehicle", {})] == ["volvo"]

    def down(texts):
        raise ProviderError("down")
    assert [r["key"] for r in Memory(store, down, "test/e").search("pizza", {})] == ["meal"]


SKILL = b"---\nname: release-notes\ndescription: Write release notes for a version\n---\n# Steps\n1. Read the log.\n"


def test_skills_from_zip_and_folder(home, tmp_path):
    library = Library()
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        archive.writestr("pack/SKILL.md", SKILL)
        archive.writestr("pack/references/style.md", "Be short.")
    (tmp_path / "skill.zip").write_bytes(data.getvalue())
    assert library.install_from(str(tmp_path / "skill.zip"))[0]["name"] == "release-notes"
    skill = library.get("release-notes")
    assert skill["enabled"] and skill["files"]["references/style.md"]["text"] == "Be short."
    library.enable("release-notes", False)
    assert library.usable() == [s for s in library.usable() if s["name"] != "release-notes"]
    library.remove("release-notes")
    assert library.get("release-notes") is None
    with pytest.raises(SkillError):
        library.install({"../SKILL.md": SKILL}, "x")
    with pytest.raises(SkillError):
        library.install_from("http://example.org/repo")



def test_skills_from_a_git_repository_are_updated_from_it_and_say_what_they_need(home, tmp_path):
    import subprocess

    def commit(version, extra="", path=None):
        if path:
            (repo / path).mkdir()
            (repo / path / "SKILL.md").write_text("---\nname: other-notes\ndescription: Something new\n---\nDo it.\n")
        (repo / "notes").mkdir(parents=True, exist_ok=True)
        (repo / "notes" / "SKILL.md").write_text(f"---\nname: release-notes\ndescription: Write release notes\nlicense: Apache-2.0\n"
                                                 f"compatibility: needs git\nmetadata:\n  version: '{version}'\n  author: Xnett\n"
                                                 f"  permissions: [read, run]\n  requires: [git-workflow, missing-one]\n{extra}---\nRead the log.\n")
        subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
        subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.org", "commit", "-qm", version], check=True)

    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    commit("1.0")
    library = Library()
    with pytest.raises(SkillError, match="not one of your skill sources"):
        library.install_from(str(repo), allowed=["https://github.com/Xnett-Dev/"])
    library.install_from(str(repo), allowed=[str(tmp_path)])
    skill = library.get("release-notes")
    assert (skill["label"], skill["author"], skill["license"], skill["compatibility"]) == ("1.0", "Xnett", "Apache-2.0", "needs git")
    assert skill["permissions"] == ["read", "run"] and skill["requires"] == ["git-workflow", "missing-one"]
    assert "missing-one" in skill["missing"]
    library.enable("release-notes", False)
    commit("1.1", path="other")      # a skill that appears in the same repository later is not installed by an update
    assert library.update() == [{"name": "release-notes", "before": "1.0", "after": "1.1", "warnings": []}]
    assert library.get("release-notes")["label"] == "1.1" and not library.get("release-notes")["enabled"]
    assert library.get("other-notes") is None
    with pytest.raises(SkillError, match="no skill named"):
        library.update("nothing-here")


def test_skill_sources_cannot_be_left_by_dots_links_or_look_alike_hosts(home, tmp_path):
    from xnloom.skills.library import trusted
    allowed = ["https://github.com/trusted"]
    assert trusted("https://github.com/trusted/repo", allowed) and trusted("https://GitHub.com/trusted", allowed)
    for source in ("https://github.com/trusted/../evil/repo", "https://github.com/trusted/%2e%2e/evil", "https://github.com/trusted/evil%2F..%2Frepo",
                   "https://github.com@evil.org/trusted/repo", "https://github.com.evil.org/trusted/repo", "https://github.com/trustedx/repo",
                   "http://github.com/trusted/repo", "https://github.com/trusted/repo?x=1"):
        assert not trusted(source, allowed), source
    (tmp_path / "trusted" / "sub").mkdir(parents=True)
    (tmp_path / "evil").mkdir()
    (tmp_path / "trusted" / "out").symlink_to(tmp_path / "evil")
    folder = [str(tmp_path / "trusted")]
    assert trusted(str(tmp_path / "trusted" / "sub"), folder)
    assert not trusted(str(tmp_path / "trusted" / ".." / "evil"), folder) and not trusted(str(tmp_path / "trusted" / "out"), folder)
    (tmp_path / "evil" / "SKILL.md").write_bytes(SKILL)
    with pytest.raises(SkillError, match="not one of your skill sources"):    # a list written by hand as one text
        Library().install_from(str(tmp_path / "evil"), allowed=str(tmp_path / "trusted"))


def test_skill_facts_in_other_forms_do_not_break_a_skill():
    from xnloom.skills import engine
    fields, _, _ = engine.package({"SKILL.md": b"---\nname: data-report\ndescription: Make a report\ndependencies: python>=3.8, pandas >= 1.5.0\n"
                                                 b"metadata:\n  permissions: {network: true, run: false}\n  requires: {python: [pandas]}\n---\nDo it.\n"})
    assert fields["dependencies"] == ["python>=3.8", "pandas >= 1.5.0"] and fields["permissions"] == ["network"] and fields["requires"] == []
    fields, _, _ = engine.package({"SKILL.md": b"---\nname: data-report\ndescription: Make a report\nmetadata:\n  requires: [git-workflow, Not A Skill]\n---\nDo it.\n"})
    assert fields["requires"] == ["git-workflow"]


def test_one_source_that_fails_does_not_stop_the_update_of_the_others(home, tmp_path):
    def skill(folder, name, version):
        (folder / name).mkdir(parents=True, exist_ok=True)
        (folder / name / "SKILL.md").write_text(f"---\nname: {name}\ndescription: Notes\nmetadata:\n  version: '{version}'\n---\nDo it.\n")

    first, second = tmp_path / "first", tmp_path / "second"
    skill(first, "first-notes", "1.0")
    skill(second, "second-notes", "1.0")
    library = Library()
    library.install_from(str(first))
    library.install_from(str(second))
    skill(first, "first-notes", "1.1")
    (first / "broken").mkdir()
    (first / "broken" / "SKILL.md").write_text("no header at all")      # a broken skill beside it is not asked for
    import shutil
    shutil.rmtree(second)
    found = {row["name"]: row for row in library.update()}
    assert (found["first-notes"]["after"], found["first-notes"].get("error")) == ("1.1", None)
    assert found["second-notes"]["after"] == "1.0" and "is not there any more" in found["second-notes"]["error"]
    assert library.get("second-notes")["label"] == "1.0"


def models(**change):
    rows = [router.Model("home", "qwen3-coder-30b", True, 64000, False, True), router.Model("home", "gemma-4b", True, 8000, True, True),
            router.Model("cloud", "big", False, 200000, True, True)]
    for row in rows:
        for key, value in change.get(row.id, {}).items():
            setattr(row, key, value)
    return rows


def test_routing_by_task_and_limits():
    assert router.choose("fix the bug in app.py", models()).model == "home/qwen3-coder-30b"
    assert router.choose("oppsummer teksten", models()).model == "home/gemma-4b"
    assert router.choose("what is this", models(), images=True).model == "home/gemma-4b"
    assert router.choose("hello", models(), tokens=100_000).model == "cloud/big"
    none = router.choose("hello", models(), tokens=100_000, local_only=True)
    assert none.model is None and {"model": "cloud/big", "why": "only local models are allowed here"} in none.excluded


def test_private_text_stays_local_and_routes_win():
    routes = {"chat": "cloud/big"}
    assert router.choose("hello", models(), routes=routes).model == "cloud/big"
    assert router.choose("my password is x, hello", models(), routes=routes).model.startswith("home/")
    assert router.choose("hello", models(**{"gemma-4b": {"success": 0.1}})).model == "home/qwen3-coder-30b"


def test_price_counts_for_remote_models_only():
    rows = [router.Model("a", "cheap", False, 200000, True, True, price=(0.1, 0.4)), router.Model("b", "dear", False, 200000, True, True, price=(15, 75)),
            router.Model("home", "free", True, 200000, True, True, price=(9, 9))]
    assert rows[1].cost == 30 and rows[2].cost is None
    chosen = router.choose("hello", rows[:2], prefer_local=False)
    assert chosen.model == "a/cheap" and "per million tokens" in chosen.candidates[0]["why"]
    capped = router.choose("hello", rows, prefer_local=False, max_cost=1)
    assert {"model": "b/dear", "why": "costs about $30 per million tokens, more than your limit of $1"} in capped.excluded
    assert not any(e["model"] == "home/free" for e in capped.excluded)
    # A price the provider leaves out is no reason to leave a model out.
    assert router.choose("hello", [router.Model("c", "unknown", False, 200000, True, True)], max_cost=0.01).model == "c/unknown"


def test_measured_shows_how_much_input_came_from_the_prompt_cache(tmp_path):
    import json
    from xnloom.sessions.store import Store
    store = Store(tmp_path / "x.db")
    session = store.create_session("assistant")["id"]
    for model, usage in (("a/m", {"input_tokens": 1000, "cached_tokens": 600}), ("a/m", {"input_tokens": 1000, "cached_tokens": 0}),
                         ("b/m", {"input_tokens": 500}), ("c/m", None)):
        task = store.create_task(session, "x")["id"]
        store.update("tasks", task, model=model, status="completed", usage=json.dumps(usage) if usage else None)
    found = store.measured()
    assert found["a/m"]["cached"] == 0.3 and found["b/m"]["cached"] == 0 and found["c/m"]["cached"] is None
    store.close()


def test_openrouter_prices_are_read_per_million_tokens():
    from xnloom.providers.openai import _price
    assert _price({"prompt": "0.000003", "completion": "0.000015"}) == {"price": [3.0, 15.0]}
    assert _price({"prompt": "-1", "completion": "0"}) == {} and _price(None) == {} and _price({"prompt": "x"}) == {}


def test_config_is_strict_and_private(home):
    config.save(config.Config(providers=[config.ProviderConfig("ollama", "ollama")]))
    assert config.load().provider("ollama").is_local
    path = config.config_dir() / "config.yaml"
    assert path.stat().st_mode & 0o077 == 0
    path.write_text("providers:\n- name: x\n  kind: nope\n")
    with pytest.raises(config.ConfigError, match="unknown kind"):
        config.load()
    config.set_secret("provider:x", "s3cret")
    assert config.get_secret("provider:x") == "s3cret" and "s3cret" not in path.read_text()
    assert (config.config_dir() / "secrets.json").stat().st_mode & 0o077 == 0
    config.set_secret("provider:x", None)
    assert config.get_secret("provider:x") is None


def test_store_refuses_a_newer_file(tmp_path):
    path = tmp_path / "x.db"
    Store(path).close()
    db = sqlite3.connect(path)
    db.execute("PRAGMA user_version=99")
    db.commit()
    db.close()
    with pytest.raises(RuntimeError, match="newer xnloom"):
        Store(path)


def test_events_are_numbered_and_resumable(store):
    session = store.create_session("assistant")
    task = store.create_task(session["id"], "hi")
    for n in range(3):
        store.add_event(task["id"], "delta", {"n": n})
    assert [e["data"]["n"] for e in store.events(task["id"], after=1)] == [1, 2]
    assert store.interrupted() == [task["id"]] and store.interrupted() == []
    assert json.dumps(store.sessions("hi")) and store.sessions("100%") == []
