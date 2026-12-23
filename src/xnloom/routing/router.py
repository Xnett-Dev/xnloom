"""Choose a model for a request, and say why.

First the request is classified, then every available model is checked against what must hold (privacy, images, tools,
context), and the rest are ranked. A route the user set for a class wins over the ranking. Every model that was left out
is listed with its reason, so the choice can be shown and questioned.

Classification compares the request with the example sentences below. With an embedding model the comparison is by
meaning; without one it is by words, and the decision says which was used.
"""
from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field

from xnloom.providers.embeddings import similarity

EXAMPLES = {
    "code": ["write a function", "fix this bug in the code", "refactor the module and run the tests", "why does this stack trace appear",
             "add an endpoint to the API", "lag et skript", "rett feilen i koden", "skriv en test for denne klassen"],
    "reasoning": ["prove that this holds", "compare the alternatives and recommend one", "plan the architecture step by step",
                  "analyse the root cause", "work out the probability", "vurder alternativene og anbefal en løsning", "finn årsaken til problemet"],
    "summary": ["summarise this text", "translate to English", "make this shorter", "list the main points", "oppsummer teksten", "oversett til norsk"],
    "chat": ["hello, how are you", "what is the capital of France", "tell me about this topic", "hei, hva kan du gjøre", "forklar kort hva dette er"],
}
_CODE = re.compile(r"```|\b(def|class|import|function|SELECT|Traceback|npm|cargo|pytest|git)\b|[\w/]+\.(py|rs|ts|tsx|js|go|java|c|cpp|sh|ya?ml|sql)\b")
# Text that should not leave the machine. Deliberately broad: a wrong match only means a local model answers.
PRIVATE = re.compile(r"\b(password|passord|api[_ -]?key|secret|private key|fødselsnummer|personnummer|social security|patient|pasient|konfidensiel|confidential)\w*"
                     r"|-----BEGIN|\b\d{6}\s?\d{5}\b", re.I)
_WORD = re.compile(r"[^\W\d_]{2,}")
_STOP = frozenset("the a an and or to of in on is are this that it me my with for what how why do does you can en et og å er det den som på til for med hva hvordan".split())
_SIZE = re.compile(r"(?<![\d.])(\d+(?:\.\d+)?)b\b", re.I)


@dataclass
class Model:
    provider: str
    id: str
    local: bool
    context: int | None = None
    vision: bool | None = None      # None: the server does not say
    tools: bool | None = None
    embeddings: bool = False
    # Measured by this harness on real runs; None until there are enough of them.
    success: float | None = None
    tokens_per_second: float | None = None
    price: tuple[float, float] | None = None   # US dollars per million tokens in and out, when the provider or you say so
    cached: float | None = None   # share of input read from the provider's prompt cache in your runs; None before any
    pictures: bool = False        # makes pictures, not answers (the image model, or a name like dall-e or flux)

    @property
    def cost(self) -> float | None:
        """Dollars per million tokens of a typical request, which reads about three times what it writes."""
        return None if self.local or not self.price else round((3 * self.price[0] + self.price[1]) / 4, 2)

    @property
    def name(self) -> str:
        return f"{self.provider}/{self.id}"


@dataclass
class Decision:
    model: str | None
    request_class: str
    reason: str
    method: str                                         # "words", "meaning", "route" or "chosen"
    candidates: list[dict] = field(default_factory=list)   # best first: {"model", "score", "why"}
    excluded: list[dict] = field(default_factory=list)     # {"model", "why"}


def _words(text: str) -> set[str]:
    return {w for w in _WORD.findall(text.lower()) if w not in _STOP}


def classify(text: str, embed: Callable | None = None) -> tuple[str, str]:
    """(class, method)."""
    if _CODE.search(text):
        return "code", "words"
    head = text[:2000]
    if embed is not None:
        labels = [(name, example) for name, examples in EXAMPLES.items() for example in examples]
        vectors = embed([head, *(example for _, example in labels)])
        if vectors:
            best = max(zip(labels, vectors[1:]), key=lambda row: similarity(vectors[0], row[1]))
            return best[0][0], "meaning"
    words = _words(head)
    scores = {name: max(len(words & _words(e)) / (len(_words(e)) or 1) for e in examples) for name, examples in EXAMPLES.items()}
    best = max(scores, key=scores.get)
    return (best if scores[best] >= 0.5 else "chat"), "words"


def choose(text: str, models: list[Model], *, images: bool = False, needs_tools: bool = False, tokens: int = 0, local_only: bool = False,
           routes: dict | None = None, embed: Callable | None = None, prefer_local: bool = True, max_cost: float | None = None) -> Decision:
    label, method = classify(text, embed)
    private = bool(PRIVATE.search(text))
    fits, out = [], []
    for model in models:
        why = None
        if model.embeddings:
            why = "makes embeddings, not answers"
        elif model.pictures:
            why = "makes pictures, not answers"
        elif local_only and not model.local:
            why = "only local models are allowed here"
        elif private and not model.local:
            why = "the request looks private, so it stays on local models"
        elif images and model.vision is False:
            why = "cannot read images"
        elif needs_tools and model.tools is False:
            why = "cannot use tools"
        elif model.context and tokens > model.context * 0.8:
            why = f"its context of {model.context} tokens is too small"
        elif max_cost is not None and model.cost is not None and model.cost > max_cost:
            why = f"costs about ${model.cost:g} per million tokens, more than your limit of ${max_cost:g}"
        if why:
            out.append({"model": model.name, "why": why})
        else:
            fits.append(model)
    if not fits:
        return Decision(None, label, "no available model fits this request", method, excluded=out)
    wanted = (routes or {}).get("vision" if images else label)
    if wanted and any(m.name == wanted for m in fits):
        return Decision(wanted, label, f"your route for {'images' if images else label}", "route", [{"model": wanted, "score": None, "why": "your route"}], out)
    ranked = sorted(((*_score(m, label, images, prefer_local), m.name) for m in fits), key=lambda r: (-r[0], r[2]))
    rows = [{"model": name, "score": round(points, 1), "why": ", ".join(why)} for points, why, name in ranked]
    return Decision(rows[0]["model"], label, f"{label}: {rows[0]['why'] or 'the only model that fits'}", method, rows, out)


def _score(model: Model, label: str, images: bool, prefer_local: bool) -> tuple[float, list[str]]:
    points, why = 0.0, []
    name = model.id.lower()
    if prefer_local and model.local:
        points, why = points + 3, [*why, "local"]
    if images and model.vision:
        points, why = points + 3, [*why, "reads images"]
    if label == "code" and re.search(r"cod(e|er|ex)|devstral", name):
        points, why = points + 2, [*why, "made for code"]
    size = max((float(s) for s in _SIZE.findall(name)), default=None)
    if size:
        # Hard work gains from a larger model; short work from a faster one.
        if label in ("code", "reasoning"):
            points += min(size, 120) / 40
            why.append(f"{size:g}B parameters")
        elif size <= 12:
            points, why = points + 1, [*why, "small and quick"]
    if model.success is not None:
        points, why = points + (model.success - 0.8) * 5, [*why, f"{model.success:.0%} of its runs here succeeded"]
    if model.tokens_per_second:
        points, why = points + min(model.tokens_per_second, 100) / 100, [*why, f"{model.tokens_per_second:.0f} tokens/s here"]
    if model.cost is not None:
        # Every dollar counts more for small work than for hard work, where a stronger model saves rounds.
        weight = 1 if label in ("code", "reasoning") else 2
        points, why = points - min(model.cost * weight / 10, 3), [*why, "free" if model.cost == 0 else f"about ${model.cost:g} per million tokens"]
    return points, why
