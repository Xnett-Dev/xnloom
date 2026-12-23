"""Backups, restoring them, moving the settings, and finding model servers on this computer."""
import io
import json
import sqlite3
import tarfile

import pytest

from xnloom import care, config
from xnloom.cli.main import main
from xnloom.providers import discover


def test_a_backup_brings_back_sessions_memory_settings_and_skills(harness, home, tmp_path):
    session = harness.store.create_session("assistant", title="Kept")
    fact = harness.memory.save("user", "", "build server", "kestrel")
    skill = config.data_dir() / "skills" / "notes"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("---\nname: notes\ndescription: Notes\n---\nWrite notes.\n")
    saved = care.backup(tmp_path / "b.tar.gz")
    assert saved["settings"] and saved["skills"] == ["notes"] and saved["database"] > 0
    with tarfile.open(tmp_path / "b.tar.gz") as tar:
        assert "secrets.json" not in tar.getnames()

    harness.close()
    harness.close = lambda: None
    (config.data_dir() / "xnloom.db").unlink()
    config.save(config.Config(default_model="other/model"))
    (skill / "SKILL.md").unlink()

    before = care.restore(tmp_path / "b.tar.gz")
    assert before.exists() and care.read(before)["settings"]
    rows = sqlite3.connect(config.data_dir() / "xnloom.db").execute("SELECT title FROM sessions WHERE id=?", (session["id"],)).fetchall()
    assert rows == [("Kept",)]
    facts = sqlite3.connect(config.data_dir() / "xnloom.db").execute("SELECT content FROM memory WHERE id=?", (fact["id"],)).fetchall()
    assert facts == [("kestrel",)]
    assert config.load().default_model == "auto" and (skill / "SKILL.md").exists()


def _tar(path, members):
    with tarfile.open(path, "w:gz") as tar:
        for name, body in members.items():
            info = tarfile.TarInfo(name)
            info.size = len(body)
            tar.addfile(info, io.BytesIO(body))


@pytest.mark.parametrize("name", ["../outside", "/etc/passwd", "bin/run.sh"])
def test_a_backup_with_other_files_is_refused(home, tmp_path, name):
    _tar(tmp_path / "bad.tar.gz", {"manifest.json": json.dumps({"format": 1, "database": 1}).encode(), name: b"x"})
    with pytest.raises(care.CareError, match="never does"):
        care.read(tmp_path / "bad.tar.gz")
    assert not (tmp_path / "outside").exists()


def test_a_backup_of_a_newer_version_is_refused(home, tmp_path):
    _tar(tmp_path / "new.tar.gz", {"manifest.json": json.dumps({"format": 1, "database": 999, "xnloom": "9.0"}).encode()})
    with pytest.raises(care.CareError, match="newer xnloom"):
        care.read(tmp_path / "new.tar.gz")


def test_settings_move_without_secrets_and_a_broken_file_changes_nothing(home):
    config.save(config.Config(providers=[config.ProviderConfig("lab", "openai-compatible", "http://127.0.0.1:9/v1")]))
    config.set_secret("provider:lab", "secret-value")
    text = care.export_settings()
    assert "lab" in text and "secret-value" not in text
    with pytest.raises(config.ConfigError):
        care.import_settings("providers:\n- name: x\n  kind: nonsense\n")
    assert config.load().providers[0].name == "lab"
    kept = care.import_settings(text.replace("lab", "work"))
    assert config.load().providers[0].name == "work" and "lab" in kept.read_text()


def test_backup_and_restore_from_the_command_line(home, tmp_path, capsys):
    config.save(config.Config(default_model="a/b"))
    assert main(["backup", str(tmp_path / "c.tar.gz")]) == 0
    config.save(config.Config(default_model="c/d"))
    assert main(["restore", str(tmp_path / "c.tar.gz"), "--yes"]) == 0
    assert config.load().default_model == "a/b"
    assert "Restored" in capsys.readouterr().out


def test_model_servers_on_this_computer_are_found(model, monkeypatch):
    base = model.url.removesuffix("/v1")
    monkeypatch.setattr(discover, "PLACES", [("llamacpp", model.url, "/models", "llama.cpp"), ("vllm", "http://127.0.0.1:9/v1", "/models", "vLLM")])
    found = discover.find()
    assert found == [{"kind": "llamacpp", "base_url": model.url, "label": "llama.cpp", "models": 1, "examples": ["test-model"]}]
    assert discover.find([base]) == []      # already added


def test_the_server_offers_what_it_found(server, model, monkeypatch):
    monkeypatch.setattr(discover, "PLACES", [("lmstudio", model.url, "/models", "LM Studio"), ("llamacpp", model.url, "/models", "llama.cpp")])
    # The harness of the fixture already has this address as its provider "test".
    assert server.ok("GET", "/settings/providers/found") == {"found": []}
    server.ok("DELETE", "/settings/providers/test")
    assert [r["label"] for r in server.ok("GET", "/settings/providers/found")["found"]] == ["LM Studio", "llama.cpp"]


@pytest.mark.parametrize("failure", ["empty", "bad_database", "staging"])
def test_restore_rejects_before_swap(home, tmp_path, failure, monkeypatch):
    config.save(config.Config(default_model="kept"))
    db = config.data_dir() / care.DATABASE
    db.parent.mkdir(exist_ok=True, parents=True)
    db.write_bytes(b"original")
    archive = tmp_path / "backup.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        manifest = dict(format=care.FORMAT, database=int(failure == "bad_database"), settings=failure == "staging", skills=[])
        for name, body in [("manifest.json", json.dumps(manifest).encode()), ("config.yaml", b"{}")]:
            item = tarfile.TarInfo(name)
            item.size = len(body)
            tar.addfile(item, io.BytesIO(body))
        if failure == "bad_database":
            tar.add(db, care.DATABASE)
    if failure == "staging":
        def fail(*args):
            raise OSError("staging failed")
        monkeypatch.setattr(config, "write_private", fail)
    with pytest.raises((care.CareError, OSError)):
        care.restore(archive)
    assert db.read_bytes() == b"original" and config.load().default_model == "kept"
