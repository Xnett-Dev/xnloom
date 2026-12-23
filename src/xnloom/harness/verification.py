"""Research and verification of an assistant's own answers.

A request gets an execution mode before the run starts, from cheap signals only (no model call), so a simple question
stays as fast as before:

* direct    - answer straight away (small talk, opinions, things the bot knows or can do with its own tools);
* verified  - identification ("what/who/which is this", an image to identify) or anything that depends on today
              (schedules, news, prices, versions, opening hours): check the answer against a source first;
* deep      - an explicit research or comparison request: at least two independent sources;
* multi     - an image to identify that also needs facts from the web: a vision reading plus research.

When the bot writes its final answer, review() looks at the evidence the run actually collected (URLs in tool results,
web searches and fetches, research workers) and, at most max_checks times, sends the run back once with a concrete
note: check before answering, cite only sources it saw, find a second source. It never invents a verdict itself; the
model does the research with the tools it already has. uncertainty() turns the same evidence into signals that are
shown with the answer: how many independent sources, whether the answer cites any, whether it was time-dependent.

Applies to the assistant's top-level run only, never to the sub-agents it starts.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from urllib.parse import urlparse

from xnloom.harness.roles import DEFAULT, ToolRoles

DIRECT, VERIFIED, DEEP, MULTI = "direct", "verified", "deep", "multi"
MODES = (DIRECT, VERIFIED, DEEP, MULTI)

# How often review() may send the run back, per mode. Bounded so research cannot loop.
MAX_CHECKS = {DIRECT: 0, VERIFIED: 2, DEEP: 3, MULTI: 2}
# Independent sources (distinct sites) wanted before the answer, per mode.
MIN_SOURCES = {DIRECT: 0, VERIFIED: 1, DEEP: 2, MULTI: 1}

# Norwegian and English signals; matched on word boundaries, case-insensitive.
_IDENTIFY = re.compile(
    r"\b(hva|hvem|hvilken|hvilket|hvilke|what|who|which|whose|identify|identifiser|gjenkjenn|recogni[sz]e)\b"
    r".{0,60}\b(dette|this|that|denne|disse|these|those|det her|den her)\b", re.I | re.S)
_TIME = re.compile(
    r"\b(i dag|idag|nå|akkurat nå|i kveld|i morgen|i går|denne uka|siste|nyeste|latest|today|tonight|tomorrow|yesterday|"
    r"now|currently|current|this week|recent|news|nyheter|pris|prisen|price|kurs|rate|schedule|tv-guide|tv guide|"
    r"program|sendetid|airs|åpningstid|opening hours|release|versjon|version|vær|weather|score|resultat|result)\b", re.I)
_DEEP = re.compile(
    r"\b(undersøk|research|sammenlign|compare|comparison|analyser|analyse|analyze|kartlegg|oversikt over|"
    r"fordeler og ulemper|pros and cons|evaluate|vurder|finn ut|find out|dokumenter|grundig|thorough|kilder|sources)\b",
    re.I)
_SMALL_TALK = re.compile(r"^\s*(hei|hallo|heisann|takk|tusen takk|ok|okei|god morgen|god natt|hi|hello|thanks|thank you)"
                         r"[\s!.,:)]*$", re.I)
# About the owner or their own data (calendar, home, memory): never checked on the web.
_PERSONAL = re.compile(r"\b(min|mitt|mine|meg|jeg|vår|vårt|våre|my|mine|me|our|ours|i am|i'm)\b", re.I)
_URL = re.compile(r"https?://[^\s<>\"')\]]+", re.I)


@dataclass
class Plan:
    mode: str = DIRECT
    reasons: list = field(default_factory=list)
    checks: int = 0                    # review() rounds used

    @property
    def max_checks(self) -> int:
        return MAX_CHECKS[self.mode]

    @property
    def min_sources(self) -> int:
        return MIN_SOURCES[self.mode]


def classify(request: str, images: int = 0) -> Plan:
    """The execution mode for a request, from its text and whether images are attached. No model call."""
    text = " ".join((request or "").split())
    if not text and not images:
        return Plan(DIRECT, ["empty request"])
    if _SMALL_TALK.match(text):
        return Plan(DIRECT, ["small talk"])
    identify, timely, deep = bool(_IDENTIFY.search(text)), bool(_TIME.search(text)), bool(_DEEP.search(text))
    if _PERSONAL.search(text) and not images and not deep:
        # "When is my dentist appointment tomorrow?", "What is my husband's name?": the owner's own data, not the web.
        return Plan(DIRECT, ["about the owner's own data"])
    reasons = [r for r, hit in (("identification", identify), ("time-dependent", timely), ("research request", deep),
                                ("image attached", bool(images))) if hit]
    if images and (identify or timely):
        return Plan(MULTI, reasons)
    if deep and len(text) > 40:
        return Plan(DEEP, reasons)
    if identify or timely:
        return Plan(VERIFIED, reasons)
    return Plan(DIRECT, reasons or ["no research signal"])


def instruction(plan: Plan) -> str:
    """The mode's line for the request context (in front of the user message; the system prompt stays the same)."""
    if plan.mode == DIRECT:
        return ""
    why = ", ".join(plan.reasons)
    if plan.mode == VERIFIED:
        need = "check your answer against at least one source (web_search/web_fetch or a research worker) before answering"
    elif plan.mode == DEEP:
        need = "research it: use at least two independent sources and compare them before answering"
    else:
        need = ("read the image carefully (logos, captions, text), form a hypothesis, then check it against a source "
                "(for TV: the channel's schedule for the date and time above) before answering")
    return (f"Mode: {plan.mode} ({why}). For this request, {need}. End the answer with the sources you used (URLs). "
            "If you could not verify it, say so plainly and give your best guess as a guess.")


@dataclass
class Evidence:
    seen_urls: set = field(default_factory=set)     # URLs that appeared in tool results
    searches: int = 0
    fetches: int = 0
    research_workers: int = 0

    @property
    def sites(self) -> set:
        return {_site(u) for u in self.seen_urls} - {""}

    @property
    def checked(self) -> bool:
        return bool(self.searches or self.fetches or self.research_workers)


def _site(url: str) -> str:
    host = (urlparse(url).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


def _clean(url: str) -> str:
    return url.rstrip(".,;:!?")


def _call_names(message: dict) -> list:
    """(id, name) of the tool calls in an assistant message, OpenAI or Ollama shape."""
    out = []
    for call in message.get("tool_calls") or []:
        fn = call.get("function") or {}
        out.append((call.get("id"), fn.get("name") or call.get("name")))
    return out


def own_work(tools_used: list, roles: ToolRoles = DEFAULT) -> bool:
    """The run worked on the owner's own systems and never searched the web: the web is no source for that answer ("update
    os-patch.yml now" reads as time-dependent, and a finished commit was sent back for web research)."""
    names = {t.get("tool") for t in tools_used if isinstance(t, dict)}
    return bool(names & roles.own_work) and not names & {"web_search", "web_fetch"}


def evidence(messages: list, tools_used: list, roles: ToolRoles = DEFAULT) -> Evidence:
    """What the run actually looked at: URLs in web tool and worker results, and its web and research worker calls."""
    ev = Evidence()
    calls, position = [], 0
    for m in messages:
        if not isinstance(m, dict):
            continue
        if m.get("role") == "assistant":
            calls, position = _call_names(m), 0
        elif m.get("role") == "tool":
            by_id = dict(calls).get(m.get("tool_call_id")) if m.get("tool_call_id") else None
            name = by_id or (calls[position][1] if position < len(calls) else None)
            position += 1
            if name in roles.sources:
                ev.seen_urls.update(_clean(u) for u in _URL.findall(str(m.get("content") or "")))
    for used in tools_used:
        name, args = used.get("tool"), used.get("arguments") or {}
        if name == "web_search":
            ev.searches += 1
        elif name == "web_fetch":
            ev.fetches += 1
            if args.get("url"):
                ev.seen_urls.add(_clean(str(args["url"])))
        elif roles.research(name, args):
            ev.research_workers += 1
    return ev


def cited(answer: str) -> set:
    return {_clean(u) for u in _URL.findall(answer or "")}


def unseen(answer: str, ev: Evidence) -> list:
    """URLs the answer cites that never appeared in a tool result (and whose site was not seen either)."""
    return sorted(u for u in cited(answer) if u not in ev.seen_urls and _site(u) not in ev.sites)


def doubt(answer: str, ev: Evidence) -> str:
    """Why review() sends the answer back, in a few words for the user."""
    if not ev.checked:
        return "Uncertainty detected: not checked against a source"
    if unseen(answer, ev):
        return "Hypothesis rejected: cites sources it never saw"
    return "Cross-checking sources: a second independent source is needed"


def review(plan: Plan, answer: str, ev: Evidence, roles: ToolRoles = DEFAULT) -> str | None:
    """A note that sends the run back before its answer is delivered, or None to deliver it. Counts the round."""
    if plan.mode == DIRECT or plan.checks >= plan.max_checks or not (answer or "").strip():
        return None
    note = None
    if not ev.checked:
        note = ("Before you answer: this request needs a check (" + ", ".join(plan.reasons) + "). Verify your answer "
                f"with web_search/web_fetch or {roles.helper}, then answer with the sources you used. If nothing can be verified, "
                "say so plainly.")
    elif bad := unseen(answer, ev):
        note = ("These sources in your answer did not appear in any tool result: " + ", ".join(bad[:5]) + ". Cite only "
                "sources you actually saw (fetch them first if they matter), then give the answer again.")
    elif len(ev.sites) < plan.min_sources and plan.mode in (DEEP,):
        note = ("You have " + str(len(ev.sites)) + " independent source(s); this request needs at least "
                + str(plan.min_sources) + ". Check one more independent source, then answer and say where they agree "
                "or differ.")
    if note:
        plan.checks += 1
    return note


def uncertainty(plan: Plan, answer: str, ev: Evidence) -> dict:
    """Signals for the answer, from evidence rather than the model's own confidence."""
    sites = sorted(ev.sites)
    cites = cited(answer)
    signals = []
    if plan.mode != DIRECT and not ev.checked:
        signals.append("not checked against any source")
    if plan.mode != DIRECT and not cites:
        signals.append("no sources cited")
    if unseen(answer, ev):
        signals.append("cites sources that were not seen")
    if "time-dependent" in plan.reasons:
        signals.append("time-dependent")
    level = "low"
    if plan.mode != DIRECT:
        if not ev.checked or unseen(answer, ev):
            level = "high"
        elif len(sites) < max(plan.min_sources, 1) or not cites:
            level = "medium"
    return {"mode": plan.mode, "level": level, "sources": sites[:10], "checks": plan.checks, "signals": signals}
