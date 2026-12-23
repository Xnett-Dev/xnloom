"""Model profiles: checked before they are used, the most specific one wins, installed ones replace built-in ones, and their
settings reach the model server only where they belong."""
import subprocess

import pytest
from conftest import last_text, wait

from xnloom.routing.profiles import ProfileError, Profiles, parse

QWEN = """name: qwen3
title: Qwen3
version: 1.0.0
match: ["qwen3-*", "qwen3:*"]
context: 40960
sampling: {temperature: 0.6, top_p: 0.95, top_k: 20, min_p: 0}
source: https://example.org/qwen3
"""
CODER = """name: qwen3-coder
version: 1.0.0
match: ["qwen3-coder*"]
sampling: {temperature: 0.7, top_p: 0.8, top_k: 20, repeat_penalty: 1.05}
prompt: Call tools by their exact names.
compact_at: 0.5
"""


def folder(path, **files):
    (path / "profiles").mkdir(parents=True)
    for name, text in files.items():
        (path / "profiles" / f"{name}.yaml").write_text(text)
    return path


@pytest.mark.parametrize("text, says", [
    ("name: Bad Name\nmatch: [x]", "name must be"),
    ("name: a\n", "match must be"),
    ("name: a\nmatch: [x]\nsampling: {temperature: 3}", "temperature must be a number from 0.0 to 2.0"),
    ("name: a\nmatch: [x]\nsampling: {top_k: 0.5}", "top_k must be a whole number"),
    ("name: a\nmatch: [x]\nsampling: {mirostat: 2}", "sampling has no 'mirostat'"),
    ("name: a\nmatch: [x]\ncompact_at: 1.5", "compact_at must be"),
    ("name: a\nmatch: [x]\nthink: maybe", "think must be true or false"),
    ("name: a\nmatch: [x]\nprompt: " + "x" * 1001, "prompt must be text of up to 1000"),
    ("- just\n- a list", "a profile is a mapping"),
])
def test_a_profile_that_is_wrong_is_refused_with_why(text, says):
    with pytest.raises(ProfileError, match=says):
        parse(text)


def test_an_unknown_field_is_left_out_with_a_warning():
    profile = parse("name: a\nmatch: x*\nfuture_field: 1\n")
    assert profile.match == ("x*",) and profile.warnings == ("a: unknown field 'future_field' left out",)


def test_the_most_specific_profile_wins_and_a_gateway_id_is_matched_on_its_last_part(tmp_path):
    profiles = Profiles(tmp_path / "data", folder(tmp_path / "built", qwen3=QWEN, coder=CODER))
    assert profiles.find("qwen3-8b").name == "qwen3"
    assert profiles.find("Qwen3-Coder-30B-A3B").name == "qwen3-coder"       # case does not matter; the longer pattern says more
    assert profiles.find("node-1/qwen3:14b").name == "qwen3"
    assert profiles.find("llama3.1:8b") is None


def test_an_installed_collection_replaces_the_built_in_profile_of_the_same_name(tmp_path):
    profiles = Profiles(tmp_path / "data", folder(tmp_path / "built", qwen3=QWEN))
    newer = folder(tmp_path / "mine", qwen3=QWEN.replace("1.0.0", "1.1.0").replace("40960", "65536"))
    (newer / "pack.yaml").write_text("version: 2.0.0\n")
    assert profiles.install(str(newer)) == {"source": str(newer), "version": "2.0.0", "profiles": ["qwen3"]}
    assert profiles.find("qwen3-8b").label == "qwen3 1.1.0" and profiles.find("qwen3-8b").context == 65536
    assert profiles.sources()[0]["profiles"] == 1
    profiles.remove(str(newer))
    assert profiles.find("qwen3-8b").label == "qwen3 1.0.0" and profiles.sources() == []


def test_a_collection_with_one_broken_profile_is_not_installed_at_all(tmp_path):
    profiles = Profiles(tmp_path / "data", tmp_path / "none")
    broken = folder(tmp_path / "broken", qwen3=QWEN, bad="name: bad\nmatch: [x]\nsampling: {temperature: 9}\n")
    with pytest.raises(ProfileError, match="bad.yaml: bad: sampling temperature"):
        profiles.install(str(broken))
    assert profiles.all == [] and profiles.sources() == []


def test_a_link_in_a_collection_is_never_followed(tmp_path):
    secret = tmp_path / "secret.yaml"
    secret.write_text("name: secret\nmatch: ['*']\n")
    linked = folder(tmp_path / "linked", qwen3=QWEN)
    (linked / "profiles" / "other.yaml").symlink_to(secret)
    with pytest.raises(ProfileError, match="other.yaml: not a plain file"):
        Profiles(tmp_path / "data", tmp_path / "none").install(str(linked))


def test_a_git_collection_is_fetched_again_on_update(tmp_path):
    repo = folder(tmp_path / "repo", qwen3=QWEN)
    git = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.org"]
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run([*git, "add", "."], check=True)
    subprocess.run([*git, "commit", "-qm", "one"], check=True)
    profiles = Profiles(tmp_path / "data", tmp_path / "none")
    profiles.install(str(repo))
    (repo / "profiles" / "qwen3.yaml").write_text(QWEN.replace("1.0.0", "1.0.1"))
    subprocess.run([*git, "commit", "-qam", "two"], check=True)
    assert profiles.find("qwen3-8b").version == "1.0.0"
    [row] = profiles.update()
    assert row["profiles"] == ["qwen3"] and profiles.find("qwen3-8b").version == "1.0.1"


def test_a_local_model_gets_its_profiles_sampling_and_note(harness, model, server, tmp_path):
    model.models = [{"id": "qwen3-coder-30b"}]      # the server does not say its window
    harness.profiles = Profiles(tmp_path / "data", folder(tmp_path / "built", qwen3=QWEN, coder=CODER))
    found = server.ok("GET", "/profiles")
    assert found["models"] == {"test/qwen3-coder-30b": "qwen3-coder 1.0.0"} and [p["name"] for p in found["profiles"]] == ["qwen3", "qwen3-coder"]
    _, task = server.say("hello")
    assert wait(harness, task)["status"] == "completed"
    [request] = model.requests
    assert (request["temperature"], request["top_p"], request["top_k"], request["repeat_penalty"]) == (0.7, 0.8, 20, 1.05)
    assert "Call tools by their exact names." in request["messages"][0]["content"] and last_text(request) == "hello"
    context = next(e for e in harness.store.events(task) if e["type"] == "context")["data"]
    assert context["profile"] == "qwen3-coder 1.0.0"


def test_a_service_gets_no_sampling_but_the_window_is_known(harness, model, tmp_path):
    from xnloom.routing import router
    harness.profiles = Profiles(tmp_path / "data", folder(tmp_path / "built", qwen3=QWEN))
    target = harness._target(router.Model("test", "qwen3-235b", local=False))
    assert target.sampling is None and target.profile == "qwen3 1.0.0"
    harness.config.providers[0].local = False
    [listed] = [m for m in harness.models(fresh=True)[0]]
    assert listed.context == 32000          # the server's own word comes first
    model.models = [{"id": "qwen3-8b"}]
    [listed] = [m for m in harness.models(fresh=True)[0]]
    assert listed.context == 40960          # and the profile's when the service does not say
    harness.config.providers[0].local = True
    [listed] = [m for m in harness.models(fresh=True)[0]]
    assert listed.context is None           # a server of your own may serve far less than the model was trained for


def test_the_built_in_profiles_are_read_without_a_problem(tmp_path):
    profiles = Profiles(tmp_path / "data")
    assert profiles.problems == [] and len(profiles.all) >= 10
    assert not [w for p in profiles.all for w in p.warnings]
    assert all(p.source.startswith("https://") for p in profiles.all)
