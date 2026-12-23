"""Backups, restoring them, and taking the settings to another computer.

A backup is one .tar.gz file with the database (sessions, memory, workspaces, tasks), the settings and the installed
skills. Secrets are never in it: API keys and sign-ins stay in the keyring, and are given again after a restore on
another computer. Restoring replaces all of it, after the present state was itself saved beside the data folder.
"""
from __future__ import annotations

import io
import json
import sqlite3
import tarfile
import tempfile
import time
from dataclasses import asdict
from pathlib import Path

import yaml

from xnloom import __version__, config
from xnloom.sessions.store import MIGRATIONS

FORMAT = 1
DATABASE = "xnloom.db"


class CareError(RuntimeError):
    """A backup that cannot be made or used; the message says why."""


def backup(target: Path) -> dict:
    """Write a backup to target and return what it holds. Safe while the server runs: SQLite copies a consistent state."""
    data, settings = config.data_dir(), config.config_dir() / "config.yaml"
    manifest = {"format": FORMAT, "xnloom": __version__, "made_at": time.time(), "database": 0, "settings": settings.exists(), "skills": []}
    with tempfile.TemporaryDirectory() as work:
        copy = Path(work) / DATABASE
        if (data / DATABASE).exists():
            source = sqlite3.connect(f"file:{data / DATABASE}?mode=ro", uri=True)
            with sqlite3.connect(copy) as into:
                source.backup(into)
                manifest["database"] = into.execute("PRAGMA user_version").fetchone()[0]
                # Paired devices are sign-ins, and sign-ins are never in a backup: pair them again after a restore.
                if into.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='devices'").fetchone():
                    into.execute("PRAGMA journal_mode=DELETE")     # the change goes into the file itself, not a -wal beside it
                    into.execute("DELETE FROM devices")
                    into.commit()
                    into.execute("VACUUM")
            into.close()
            source.close()
        skills = data / "skills"
        manifest["skills"] = sorted(p.name for p in skills.iterdir() if p.is_dir()) if skills.is_dir() else []
        target.parent.mkdir(parents=True, exist_ok=True)
        partial = target.with_name(f".{target.name}.part")
        with tarfile.open(partial, "w:gz") as tar:
            body = json.dumps(manifest, indent=1).encode()
            info = tarfile.TarInfo("manifest.json")
            info.size, info.mtime, info.mode = len(body), int(time.time()), 0o600
            tar.addfile(info, io.BytesIO(body))
            if copy.exists():
                tar.add(copy, DATABASE)
            if settings.exists():
                tar.add(settings, "config.yaml")
            for name in manifest["skills"]:
                tar.add(skills / name, f"skills/{name}", filter=lambda m: None if m.issym() or m.islnk() else m)
        partial.chmod(0o600)
        partial.replace(target)
    return manifest


def _members(tar: tarfile.TarFile) -> list[tarfile.TarInfo]:
    allowed = []
    for member in tar.getmembers():
        name = Path(member.name)
        if name.is_absolute() or ".." in name.parts or not (member.isfile() or member.isdir()):
            raise CareError(f"the backup holds {member.name!r}, which a backup of xnloom never does")
        if member.name not in ("manifest.json", DATABASE, "config.yaml") and name.parts[0] != "skills":
            raise CareError(f"the backup holds {member.name!r}, which a backup of xnloom never does")
        allowed.append(member)
    return allowed


def read(source: Path) -> dict:
    """What a backup holds, after checking that it is one this version can restore."""
    try:
        with tarfile.open(source, "r:gz") as tar:
            _members(tar)
            handle = tar.extractfile("manifest.json")
            if handle is None:
                raise CareError(f"{source} is not a backup of xnloom: its manifest is not a file")
            manifest = json.load(handle)
    except (OSError, tarfile.TarError, KeyError, ValueError) as exc:
        raise CareError(f"{source} is not a backup of xnloom: {exc}") from exc
    if manifest.get("format") != FORMAT:
        raise CareError(f"{source} has backup format {manifest.get('format')}; this xnloom reads format {FORMAT}")
    if manifest.get("database", 0) > len(MIGRATIONS):
        raise CareError(f"{source} was made by a newer xnloom ({manifest.get('xnloom')}); update xnloom first")
    return manifest


def restore(source: Path) -> Path:
    """Replace the database, settings and skills with the backup's. The server must not run. Returns where the state from
    before was saved."""
    manifest = read(source)
    data, settings = config.data_dir(), config.config_dir() / "config.yaml"
    before = data / "backups" / f"before-restore-{time.strftime('%Y%m%d-%H%M%S')}.tar.gz"
    data.mkdir(parents=True, exist_ok=True, mode=0o700)
    settings.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.TemporaryDirectory(dir=data) as work, tempfile.TemporaryDirectory(dir=settings.parent) as staged:
        with tarfile.open(source, "r:gz") as tar:
            tar.extractall(work, members=_members(tar), filter="data")
        unpacked = Path(work)
        db = unpacked / DATABASE
        changes = []
        if db.is_file():
            try:
                with sqlite3.connect(db.as_uri() + "?mode=ro", uri=True) as conn:
                    if (conn.execute("PRAGMA integrity_check").fetchall() != [("ok",)]
                            or conn.execute("PRAGMA user_version").fetchone()[0] != manifest["database"]
                            or not 0 < manifest["database"] <= len(MIGRATIONS)):
                        raise CareError("invalid backup database")
                    conn.execute("SELECT id, session_id FROM tasks LIMIT 0")
                    conn.execute("SELECT id FROM sessions LIMIT 0")
                conn.close()
            except sqlite3.Error as exc:
                raise CareError("invalid backup database") from exc
            db.chmod(0o600)
            changes.extend([(data / f"{DATABASE}-{suffix}", None) for suffix in ("wal", "shm")])
            changes.append((data / DATABASE, db))
        elif manifest.get("database"):
            raise CareError("missing backup database")
        if manifest.get("settings"):
            text = (unpacked / "config.yaml").read_text(encoding="utf-8")
            parse(text)
            ready = Path(staged) / "config.yaml"
            config.write_private(ready, text)
            changes.append((settings, ready))
        if manifest.get("skills"):
            skills = unpacked / "skills"
            if not skills.is_dir() or sorted(p.name for p in skills.iterdir() if p.is_dir()) != sorted(manifest["skills"]):
                raise CareError("missing skill files")
            changes.append((data / "skills", skills))
        if not changes:
            raise CareError("empty backup")
        backup(before)
        undo = []
        try:
            for live, new in changes:
                old = Path(staged if live == settings else work) / ("previous-" + live.name)
                if live.exists():
                    live.replace(old)
                undo.append((live, old, new))
                if new:
                    new.replace(live)
        except OSError:
            for live, old, new in reversed(undo):
                if new and live.exists():
                    live.replace(new)
                if old.exists():
                    old.replace(live)
            raise
    return before


# -- the settings alone

def export_settings() -> str:
    """The settings as YAML. They never hold a secret."""
    return yaml.safe_dump(asdict(config.load()), sort_keys=False, allow_unicode=True)


def parse(text: str) -> config.Config:
    with tempfile.TemporaryDirectory() as work:
        Path(work, "config.yaml").write_text(text, encoding="utf-8")
        return config.load(Path(work, "config.yaml"))


def import_settings(text: str) -> Path | None:
    """Use these settings from now on. The old file is kept beside them; returns where, or None when there was none."""
    parse(text)
    path = config.config_dir() / "config.yaml"
    kept = None
    if path.exists():
        kept = path.with_name(f"config.before-import-{time.strftime('%Y%m%d-%H%M%S')}.yaml")
        config.write_private(kept, path.read_text(encoding="utf-8"))
    config.write_private(path, text)
    return kept
