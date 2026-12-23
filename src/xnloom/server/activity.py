"""What the harness does now, in one answer for the monitor in the app's sidebar: the machine it runs on, the memory the model
servers hold, its work, today's model calls and tool runs, the latest speeds, what it learns and the health of its parts.

Every value is measured or counted from what xnloom keeps anyway (metrics.read, the store, the providers' own reports); a value
that cannot be known is None and the app leaves it out. The answer is built at most every few seconds however many windows
ask, and the providers are asked which models they hold only in the background, so a slow model server never holds it up.
"""
from __future__ import annotations

import socket
import statistics
import threading
import time
from datetime import datetime

from xnloom import __version__
from xnloom.permissions import sandbox
from xnloom.server import metrics

FRESH = 4.0         # seconds an answer is reused
LOADED_FRESH = 15.0  # seconds between asking the model servers what they hold


def _midnight() -> float:
    return datetime.now().replace(hour=0, minute=0, second=0, microsecond=0).timestamp()


class Activity:
    def __init__(self, api):
        self.api, self.h = api, api.h
        self._lock = threading.Lock()
        self._kept: tuple[float, dict] | None = None
        self._loaded: tuple[float, list[dict] | None] = (0.0, None)
        self._asking = False

    def read(self) -> dict:
        with self._lock:
            if self._kept and time.monotonic() - self._kept[0] < FRESH:
                return self._kept[1]
        found = self._build()
        with self._lock:
            self._kept = (time.monotonic(), found)
        return found

    # -- the model servers: which models they hold, asked in the background
    def _held(self) -> list[dict] | None:
        at, held = self._loaded
        if time.monotonic() - at > LOADED_FRESH and not self._asking:
            self._asking = True
            threading.Thread(target=self._ask_loaded, daemon=True, name="xnloom-loaded").start()
        return held

    def _ask_loaded(self) -> None:
        held: list[dict] | None = None
        try:
            for row in [r for r in self.h.config.providers if r.enabled]:
                try:
                    models = self.h.connect(row.name).loaded()
                except Exception:   # a provider that cannot tell is left out, as one that does not report
                    continue
                if models is not None:
                    held = (held or []) + [{"provider": row.name, "models": models}]
        finally:
            self._loaded, self._asking = (time.monotonic(), held), False

    def _build(self) -> dict:
        h, store = self.h, self.h.store
        work = store.working_counts()
        today = store.today(_midnight())
        speeds = store.speeds(50)
        models, problems = h.models()
        held = self._held()
        servers = h.mcp.status()
        skills = h.library.all()
        facts = len(h.memory.all())
        tools = len(self.api.tools()["tools"])
        inference = [{"host": row["provider"], "name": None, "percent": None, "unified": None, "temperature": None, "power": None,
                      "memory_used": sum(m.get("vram") or 0 for m in row["models"]) or None, "memory_total": None,
                      "models": [m.get("id") for m in row["models"]], "at": time.time()} for row in held or []]
        return {
            "at": time.time(),
            "host": socket.gethostname(),
            "version": __version__,
            "resources": metrics.read(str(store.path.parent)),
            "inference": inference,
            "activity": {**work, "tools_today": today["tools"], "tools_failed_today": today["tools_failed"], "models": len(models),
                         "models_loaded": sum(len(r["models"]) for r in held) if held is not None else None,
                         "mcp_connected": sum(s["status"] == "connected" for s in servers), "mcp_servers": len(servers),
                         "tools": tools, "skills": sum(bool(s.get("enabled")) for s in skills), "facts": facts},
            "today": {k: today[k] for k in ("calls", "failed", "input_tokens", "output_tokens", "remote_calls", "cost")},
            "speeds": [list(s) for s in speeds[-40:]],
            "average_tps": round(statistics.median(v for _, v in speeds), 1) if speeds else None,
            # xnloom keeps what the assistant is told to remember and the skills you add; it has no learning worker of its own.
            "learning": {"engine": False, "enabled": None, "worker": None, "facts": facts,
                         "personal_skills": sum(s.get("source") != "built-in" for s in skills)},
            "health": self._health(models, problems, servers, skills, facts, tools),
            "sessions": self._sessions(),
        }

    def _sessions(self) -> dict:
        """The sessions that work now or are open in a client, the queue, the terminals and the clients: for the monitor's rows."""
        h = self.h
        attached = h.clients.all()
        queue = h.scheduler.state()
        live = {r["session_id"]: r for r in h.working()}
        ids = list(dict.fromkeys([*live, *attached]))
        rows = []
        for session_id in ids:
            session = h.store.session(session_id)
            if session is None:
                continue
            state = h.status(session_id)
            task = live.get(session_id)
            rows.append({"id": session_id, "title": session["title"], "status": state["status"], "queue": state["queue"],
                         "model": (task or {}).get("model") or session["model"], "clients": attached.get(session_id, []),
                         "helpers": h.store.rows("SELECT count(*) AS n FROM tasks WHERE parent_id=? AND status='running'", task["id"])[0]["n"] if task else 0})
        terminals = self.api.terminals.rows() if self.api.terminals else []
        return {"rows": rows, "running": len(queue["running"]), "queued": len(queue["waiting"]),
                "background": sum(r["priority"] == "background" for r in queue["running"] + queue["waiting"]),
                "terminals": sum(t["exit_code"] is None for t in terminals), "clients": sum(len(c) for c in attached.values()),
                "limits": queue["limits"]}

    def _health(self, models, problems, servers, skills, facts, tools) -> list[dict]:
        h = self.h
        out = [{"key": "harness", "state": "ok", "detail": f"xnloom {__version__} answers on {socket.gethostname()}"}]
        try:
            out.append({"key": "memory", "state": "ok", "detail": f"{facts} fact{'s' * (facts != 1)} kept, {h.store.size() // 1024} kB in all"})
        except OSError as exc:
            out.append({"key": "memory", "state": "failed", "detail": f"the memory cannot be read: {exc}"})
        enabled = [r.name for r in h.config.providers if r.enabled]
        why = "; ".join(f"{name}: {reason}" for name, reason in problems.items())
        if not enabled:
            out.append({"key": "providers", "state": "failed", "detail": "No model provider is set up: Settings > Providers"})
        elif not models:
            out.append({"key": "providers", "state": "failed", "detail": f"No provider gives a model. {why}".strip()})
        elif problems:
            out.append({"key": "providers", "state": "degraded", "detail": f"{len(problems)} of {len(enabled)} providers did not answer. {why}"})
        else:
            out.append({"key": "providers", "state": "ok", "detail": f"{len(models)} models from {len(enabled)} provider{'s' * (len(enabled) != 1)}"})
        bad_profiles = h.profiles.problems
        chosen = h.config.default_model or "auto"
        out.append({"key": "router", "state": "degraded" if bad_profiles else "ok",
                    "detail": ("Model profiles that could not be read: " + "; ".join(bad_profiles)) if bad_profiles
                    else "Chooses the model for each request" if chosen == "auto" else f"Uses {chosen} unless a request asks for another"})
        broken = [s["name"] for s in skills if s.get("error")]
        active = sum(bool(s.get("enabled")) for s in skills)
        out.append({"key": "skills", "state": "degraded" if broken else "ok",
                    "detail": f"Skills that could not be read: {', '.join(broken)}" if broken else f"{active} of {len(skills)} skills active"})
        boxed = sandbox.available()
        out.append({"key": "tools", "state": "ok" if boxed else "degraded",
                    "detail": f"{tools} tools; {sandbox.describe()}" + ("" if boxed else ", so commands ask first")})
        if not servers:
            out.append({"key": "mcp", "state": "off", "detail": "No MCP servers are set up"})
        else:
            down = [s for s in servers if s["status"] != "connected"]
            state = "ok" if not down else "failed" if len(down) == len(servers) else "degraded"
            out.append({"key": "mcp", "state": state, "detail": "; ".join(f"{s['name']}: {s['error'] or s['status']}" for s in down)
                        or f"{len(servers)} server{'s' * (len(servers) != 1)} connected"})
        out.append({"key": "learning", "state": "off", "detail": "xnloom has no learning worker; it keeps what it is told to remember"})
        return out
