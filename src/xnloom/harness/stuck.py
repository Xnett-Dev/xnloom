"""Progress detection for the agent loop.

A run on a local model has no token, tool-call or time limit. That is right for real work, but it would also let a run
repeat the same call hundreds of times. This module is not a budget: it only looks for *no progress*. The first four
patterns follow the idea of OpenHands' StuckDetector (software-agent-sdk, MIT; no code copied):

* repeat:        the same tool calls with the same results, 4 rounds in a row;
* repeat_error:  the same tool calls failing with the same error, 3 rounds in a row;
* alternating:   two rounds alternating (A B A B A B), 6 rounds;
* no_new_info:   6 rounds in a row whose every result was short and already seen. Soft: it only nudges, because
                 checking six things that all answer "ok" is real work;
* repeat_total:  one exact call (name + arguments) made 10 times in the run, wherever;
* exploring:     40 searches with no other step between them that each found nothing new (an error, or a result this
                 run has already seen; searches that find nothing all count as the same result). A search or read that
                 returns something new is progress and is not counted: a review of a large project is such a run.

Mode `on`: the first detection adds a note to the round's last tool result, the second closes the tools and asks for
the answer, the third ends the run as a partial result. `nudge` only adds the notes; `off` does nothing.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field

from xnloom import brand
from xnloom.harness.roles import DEFAULT

REPEAT_ROUNDS = 4
REPEAT_ERROR_ROUNDS = 3
ALTERNATING_ROUNDS = 6
NO_NEW_INFO_ROUNDS = 6
REPEAT_TOTAL = 10
EXPLORE_STREAK = 40
SMALL_RESULT = 400
MODES = ("on", "nudge", "off")

NUDGE = ("[{product}: no progress - {what}. Repeating it will not change the result. Use a different approach "
         "(other arguments, another tool) or answer now with what you have established and what is still open.]")
CLOSE = ("[{product}: this run is repeating itself without progress ({what}), so its tools are closed. "
         "{final}]")
STOP_REASON = "No progress: the run kept repeating the same tool calls (stuck loop)"


def outcome_hash(text: str, arguments=None) -> str:
    """A short hash of a result. Argument values the result only echoes back (a search answering {"query": q,
    "matches": []}) are blanked first, so different searches that all find nothing count as the same outcome."""
    text = text or ""
    if isinstance(arguments, dict):
        for value in arguments.values():
            if isinstance(value, str) and len(value) >= 3:
                text = text.replace(value, "<arg>").replace(json.dumps(value)[1:-1], "<arg>")
    return hashlib.sha1(text.encode("utf-8", "replace")).hexdigest()[:16]


@dataclass
class Detection:
    pattern: str
    what: str
    level: int  # 1 nudge, 2 close the tools, 3 stop
    signature: list = field(default_factory=list)  # "tool#hash" of each repeated call: names, never argument values


@dataclass
class StuckDetector:
    mode: str = "on"
    rounds: list = field(default_factory=list)       # per round: tuple of (call key, outcome hash, error)
    seen_outcomes: set = field(default_factory=set)
    key_counts: dict = field(default_factory=dict)
    no_new_streak: int = 0
    explore_streak: int | None = EXPLORE_STREAK  # None: no exploring pattern
    explore_tools: frozenset = DEFAULT.explore
    explored: int = 0  # exploration calls that found nothing new, with no other step between them
    level: int = 0
    since: int = 0  # round index from which a new pattern must form after the last detection
    detections: list = field(default_factory=list)

    @property
    def active(self) -> bool:
        return self.mode in ("on", "nudge")

    def observe(self, calls: list[tuple[str, str, bool]]) -> Detection | None:
        """Record one round (the results of one model turn: (call key, outcome hash, is_error[, result length]) per call)
        and return a Detection when the run shows no progress, else None."""
        if not self.active or not calls:
            return None
        calls = [(c[0], c[1], bool(c[2]), c[3] if len(c) > 3 else 0) for c in calls]
        signature = tuple(sorted((key, outcome, error) for key, outcome, error, _size in calls))
        self.rounds.append(signature)
        new_info = False
        for key, outcome, error, size in calls:
            if key.split(":", 1)[0] not in self.explore_tools:
                self.explored = 0
            elif error or outcome in self.seen_outcomes:
                self.explored += 1
            self.key_counts[key] = self.key_counts.get(key, 0) + 1
            if outcome not in self.seen_outcomes:
                new_info = True
                self.seen_outcomes.add(outcome)
            if size > SMALL_RESULT:
                new_info = True  # a long result is never counted as "nothing new" (see no_new_info)
        self.no_new_streak = 0 if new_info else self.no_new_streak + 1
        found = self._pattern(calls)
        if found is None:
            return None
        pattern, what = found
        if pattern == "no_new_info" and self.level >= 1:
            self.no_new_streak = 0
            return None  # soft: it nudges once, never escalates
        self.level = min(self.level + 1, 3) if self.mode == "on" else 1
        # A new pattern has to form from here on before the next step; the totals restart for the same reason.
        self.since, self.no_new_streak, self.explored = len(self.rounds), 0, 0
        self.key_counts = {}
        detection = Detection(pattern, what, self.level, signature_of([c[0] for c in calls]))
        self.detections.append(detection)
        return detection

    def _pattern(self, calls) -> tuple[str, str] | None:
        recent = self.rounds[self.since:]
        names = ", ".join(sorted({c[0].split(":", 1)[0] for c in calls}))
        if len(recent) >= REPEAT_ERROR_ROUNDS and len(set(recent[-REPEAT_ERROR_ROUNDS:])) == 1 \
                and all(error for _k, _o, error in recent[-1]):
            return "repeat_error", f"{names} failed the same way {REPEAT_ERROR_ROUNDS} times in a row"
        if len(recent) >= REPEAT_ROUNDS and len(set(recent[-REPEAT_ROUNDS:])) == 1:
            return "repeat", f"{names} returned the same result {REPEAT_ROUNDS} times in a row"
        if len(recent) >= ALTERNATING_ROUNDS:
            tail = recent[-ALTERNATING_ROUNDS:]
            if tail[0] != tail[1] and all(tail[i] == tail[i % 2] for i in range(ALTERNATING_ROUNDS)):
                return "alternating", f"the run alternates between the same two steps ({names})"
        if self.no_new_streak >= NO_NEW_INFO_ROUNDS:
            return "no_new_info", f"the last {NO_NEW_INFO_ROUNDS} rounds of {names} returned nothing new"
        if self.explore_streak and self.explored >= self.explore_streak:
            return "exploring", (f"{self.explored} code, repository and memory searches that found nothing new, without a step "
                                 "between them that uses what was found; if the tool you need is not offered, say so and answer")
        top = max(self.key_counts.items(), key=lambda kv: kv[1], default=(None, 0))
        if top[1] >= REPEAT_TOTAL:
            return "repeat_total", f"{top[0].split(':', 1)[0]} was called {top[1]} times with the same arguments"
        return None


def signature_of(keys) -> list[str]:
    """The repeated calls as tool name plus a short hash of the exact call (name and arguments). Argument values never
    leave the run: they can hold host names, paths or search text."""
    return sorted({f"{key.split(':', 1)[0]}#{hashlib.sha1(key.encode('utf-8', 'replace')).hexdigest()[:8]}"
                   for key in keys})


def note_for(detection: Detection, final_tool: str | None, product: str = brand.NAME) -> str:
    if detection.level >= 2:
        final = (f"Call {final_tool} now with your best result." if final_tool
                 else "Answer now in plain text with what you have established and what is still open.")
        return CLOSE.format(product=product, what=detection.what, final=final)
    return NUDGE.format(product=product, what=detection.what)

