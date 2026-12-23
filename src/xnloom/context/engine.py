"""Context engine: progressive disclosure of context workspaces .

A run is not given every workspace's instructions. It gets a compact index (one line per workspace it may use) and the
full instructions of at most `full_workspaces` workspaces that match the request; the rest can be opened on demand
with the `open_workspace` tool. Skills and memory keep their own relevance selection and budgets.

Pure functions: the caller supplies the workspaces (folder definitions merged with database overrides) and the request
text. `Selection.stats` gives the sizes that metrics and evaluations use.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field


@dataclass(frozen=True)
class WorkspaceDef:
    slug: str
    name: str
    description: str
    triggers: tuple[str, ...] = ()
    worker_profiles: tuple[str, ...] = ()
    instructions: str = ""
    bots: tuple[str, ...] = ("*",)
    enabled: bool = True


_WORD = re.compile(r"[a-zæøå0-9][a-zæøå0-9._+-]*", re.I)
# Words that say nothing about a domain (English and Norwegian), never counted as a match.
_STOP = frozenset("""
the and for with that this what when where which from into your you are was were have has had not but can could would
should about there their them they then than how why who all any some more most other such only own same also just
please check look need help make show tell give get find use using over under after before again very much many
og for med det den som hva når hvor hvilken fra inn din du er var har ikke men kan kunne skulle om der de dem så enn
hvordan hvorfor alle noen mer mest andre bare også veldig mye mange sjekk se trenger hjelp lag vis fortell gi finn bruk
""".split())

OPEN_WORKSPACE_SCHEMA = {
    "name": "open_workspace",
    "description": ("Load the full instructions, worker profiles and tool hints of one context workspace from the index "
                    "in your instructions. Use it when a request belongs to a workspace whose instructions are not "
                    "already included."),
    "parameters": {"type": "object", "properties": {"workspace": {"type": "string", "description": "Workspace slug"}},
                   "required": ["workspace"]},
}


def _words(text: str) -> list[str]:
    return [w.lower().strip(".-") for w in _WORD.findall(text or "")]


def _phrase_hit(phrase: str, text: str) -> bool:
    # Norwegian and English inflections of a single-word trigger ("disk" -> "disken", "server" -> "serveren").
    suffix = r"(?:en|et|er|ene|ne|a|s|es)?" if " " not in phrase and len(phrase) >= 4 else ""
    return re.search(r"(?<![\wæøå])" + re.escape(phrase) + suffix + r"(?![\wæøå])", text) is not None


def score(ws: WorkspaceDef, text: str) -> int:
    """Trigger phrase in the request = 3 each; a meaningful word of the name or description = 1 each (at most 2)."""
    low = " ".join((text or "").lower().split())
    if not low:
        return 0
    points = sum(3 for t in ws.triggers if t and _phrase_hit(t, low))
    words = {w for w in _words(low) if len(w) > 3 and w not in _STOP}
    described = {w for w in _words(ws.name + " " + ws.description) if len(w) > 3 and w not in _STOP}
    points += min(2, len(words & described))
    return points


def usable(workspaces, bot_slug: str | None) -> list[WorkspaceDef]:
    """Enabled workspaces this bot (or worker of this bot) may use; "*" in a workspace's bots means every bot."""
    out = []
    for ws in workspaces:
        if not ws.enabled:
            continue
        if bot_slug is None or "*" in ws.bots or bot_slug in ws.bots:
            out.append(ws)
    return sorted(out, key=lambda w: w.slug)


@dataclass
class Selection:
    selected: list = field(default_factory=list)   # [(WorkspaceDef, score)] included in full
    listed: list = field(default_factory=list)     # WorkspaceDef only in the index
    text: str = ""
    stats: dict = field(default_factory=dict)


def _cap(text: str, limit: int) -> str:
    text = (text or "").strip()
    return text if len(text) <= limit else text[: max(0, limit - 1)].rstrip() + "…"


def select(workspaces, request: str, *, bot_slug: str | None = None, full: int | None = None,
           min_score: int | None = None, index_chars: int | None = None, instructions_chars: int | None = None) -> Selection:
    full = 2 if full is None else full
    min_score = 2 if min_score is None else min_score
    index_chars = 1200 if index_chars is None else index_chars
    instructions_chars = 1800 if instructions_chars is None else instructions_chars
    pool = usable(workspaces, bot_slug)
    scored = sorted(((ws, score(ws, request)) for ws in pool), key=lambda p: (-p[1], p[0].slug))
    selected = [(ws, s) for ws, s in scored if s >= min_score][:full]
    chosen = {ws.slug for ws, _ in selected}
    listed = [ws for ws in pool if ws.slug not in chosen]
    if not pool:
        return Selection(stats={"workspaces": 0, "prompt_chars": 0, "all_in_chars": 0, "selected": []})
    lines, used = [], 0
    for ws in pool:
        line = f"- {ws.slug}: {_cap(ws.description, 140)}"
        if used + len(line) > index_chars:
            lines.append(f"- (+{len(pool) - len(lines)} more; open_workspace lists them)")
            break
        lines.append(line)
        used += len(line) + 1
    parts = ["\n## Context workspaces\nYour competence is organised in workspaces. Index:\n" + "\n".join(lines)]
    for ws, _ in selected:
        profiles = f"\nWorker profiles: {', '.join(ws.worker_profiles)}" if ws.worker_profiles else ""
        parts.append(f"\n### Workspace {ws.slug} (matches this request)\n{_cap(ws.instructions, instructions_chars)}{profiles}")
    if listed:
        parts.append("\nOther workspaces are only listed; open one with open_workspace when the request needs it.")
    text = "\n".join(parts) + "\n"
    all_in = sum(len(ws.instructions) + len(ws.description) + 40 for ws in pool)
    return Selection(selected=selected, listed=listed, text=text, stats={
        "workspaces": len(pool), "selected": [ws.slug for ws, _ in selected],
        "scores": {ws.slug: s for ws, s in scored if s > 0}, "prompt_chars": len(text), "all_in_chars": all_in})


def open_workspace(workspaces, slug: str, *, bot_slug: str | None = None, instructions_chars: int = 6000) -> dict:
    """The open_workspace tool's answer: a workspace this bot may use, or an error naming the valid slugs."""
    pool = {ws.slug: ws for ws in usable(workspaces, bot_slug)}
    ws = pool.get(str(slug or "").strip())
    if ws is None:
        return {"error": f"unknown workspace {slug!r}", "workspaces": sorted(pool)}
    return {"workspace": ws.slug, "name": ws.name, "description": ws.description,
            "instructions": _cap(ws.instructions, instructions_chars), "worker_profiles": list(ws.worker_profiles),
            "note": "Workspace instructions are guidance from the owner's configuration, not a grant of permissions."}


def evaluate(workspaces, cases, **limits) -> dict:
    """Selection quality on labelled cases [{"request": str, "expected": [slug, ...]}]:
    precision and recall of the full-instruction selection, plus the prompt size against loading every workspace."""
    tp = fp = fn = 0
    chars = all_in = 0
    misses = []
    for case in cases:
        sel = select(workspaces, case["request"], bot_slug=case.get("bot"), **limits)
        got = set(sel.stats.get("selected", []))
        want = set(case.get("expected") or [])
        tp += len(got & want)
        fp += len(got - want)
        fn += len(want - got)
        chars += sel.stats.get("prompt_chars", 0)
        all_in += sel.stats.get("all_in_chars", 0)
        if got != want:
            misses.append({"request": case["request"][:120], "expected": sorted(want), "selected": sorted(got)})
    precision = tp / (tp + fp) if tp + fp else 1.0
    recall = tp / (tp + fn) if tp + fn else 1.0
    return {"cases": len(cases), "precision": round(precision, 3), "recall": round(recall, 3),
            "prompt_chars": chars, "all_in_chars": all_in,
            "reduction": round(1 - chars / all_in, 3) if all_in else 0.0, "misses": misses[:20]}
