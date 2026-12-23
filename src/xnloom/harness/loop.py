"""The agent loop: one run from a request to an answer.

The loop owns what every run needs: the model call with retries and fallbacks, keeping the request inside the model's
context, repairing small-model tool calls, spotting a run that repeats itself, and checking the answer against what the
run really did. It knows nothing about storage, approvals, users or money. Those belong to the host that starts the run:
the local server, or a platform that embeds the harness. A host subclasses `Host` and overrides what it needs.

Pairs of numbers in `Limits` are (a local model, a remote model): a local run costs nothing but time.
"""
from __future__ import annotations

import json
import time
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from dataclasses import dataclass, field
from hashlib import sha256
from importlib.resources import files

import httpx

from xnloom import __version__, brand
from xnloom.context.compaction import TAIL_TOOLS, TRIM_TO, call_key, cap_tool_output, compact_history, input_bound, local_compact_at
from xnloom.harness import claims, stuck, tool_repair, verification
from xnloom.harness.roles import ToolRoles
from xnloom.providers.base import ProviderCallNotStarted, ProviderError, ProviderResult, StreamInterrupted, ToolCall
from xnloom.providers.transport import DEADLINE, MIN_CALL_SECONDS

TRANSIENT = (429, 502, 503, 504)
LOCAL_STEP_SECONDS = 1800   # a local run has no time budget; one model or tool call is still bounded
CUT_CALL = "output limit while writing a tool call"   # in the error message of every provider adapter
CUT_CALL_RETRIES = 2
# What the model is told when the loop sends it on. A host may replace any of them (Host.notes).
NOTES = {
    "empty": "Your last reply was empty. Give the answer now, in plain text, with what you have.",
    "continue": "Continue exactly where you stopped. Do not repeat what you already wrote.",
    "truncated": ("[xnloom: your previous reply was cut off at the output limit while you were writing a tool call, so nothing "
                  "ran. Do the same work in smaller calls and keep each call's arguments short.]"),
    "claims": claims.NOTE,
    "few_calls": "[xnloom: only {left} tool calls remain in this run. Finish with what you have.]",
    "closing": ("[xnloom: the tool calls of this run are used up, so this call was not run. Only {tool} is available now: call it "
                "with your best result.]"),
}


def core_info() -> dict[str, str]:
    """Identify the installed loop and its shared compaction code, including between version bumps."""
    package = files("xnloom")
    modules = sorted(f"harness/{path.name}" for path in package.joinpath("harness").iterdir() if path.name.endswith(".py"))
    digest = sha256()
    for name in [*modules, "context/compaction.py"]:
        digest.update(name.encode() + b"\0")
        digest.update(package.joinpath(*name.split("/")).read_bytes() + b"\0")
    return {"version": __version__, "sha256": digest.hexdigest()}


class Cancelled(Exception):
    """The user stopped the run."""


class BudgetExceeded(RuntimeError):
    """The run's own limit of tool calls, time or money was reached."""


@dataclass
class Target:
    """Where a model call goes."""
    provider: object
    model: str
    name: str = ""          # the provider's name in the user's configuration
    local: bool = True      # the model runs on the user's own hardware
    context: int | None = None
    think: bool | None = None
    price: tuple[float, float] | None = None   # US dollars per million tokens in and out, for the cost of a remote call
    sampling: dict | None = None    # temperature, top_p ... sent as given, where the provider takes them (a model profile's)
    compact_at: float | None = None     # share of the window older tool results may fill (a model profile's)
    profile: str | None = None      # the model profile in use, by name and version


@dataclass
class Limits:
    """Zero means no limit. Runs on a local model ignore tool_calls and seconds; model_calls stops only runaways."""
    tool_calls: int = 60
    seconds: int | None = 1800             # None: the host sets transport.DEADLINE itself, in Host.check
    model_calls: int = 1000
    output_tokens: int = 8192
    local_output_tokens: int = 16384
    warn_at: int = 5                       # the model is told once when this many tool calls are left
    closing_calls: int = 4                 # calls of RunSpec.final_tool after the others are used up
    retries: tuple[int, int] = (5, 2)      # of a call to a busy server
    retry_wait: tuple[int, int] = (4, 2)   # seconds before the first retry; the second waits twice as long
    retries_in_total: bool = False         # count the retries of the whole run, not of one failing call
    continuations: tuple[int, int] = (5, 5)   # how often a long answer that was cut off goes on


@dataclass
class RunSpec:
    target: Target
    system: str
    messages: list[dict]
    tools: list[dict] = field(default_factory=list)       # {"name", "description", "parameters"}
    fallbacks: list[Target] = field(default_factory=list)
    limits: Limits = field(default_factory=Limits)
    parallel: frozenset = frozenset()      # tools that only read and may run side by side
    cacheable: frozenset = frozenset()     # tools whose exact repeat is answered from this run's earlier result
    changes: frozenset = frozenset()       # tools after which earlier results may no longer be true
    roles: ToolRoles = field(default_factory=ToolRoles)
    final_tool: str | None = None          # hands in the result; it stays available when the other tools are closed
    verify: verification.Plan | None = None
    check_claims: bool = True
    stuck_mode: str = "on"
    explore_streak: int | None = stuck.EXPLORE_STREAK     # None: many searches in a row are normal for this run
    repair: bool = True
    keep_partial: bool = True              # False: a failed call or a used-up limit raises, whatever was done before


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cached_tokens: int = 0
    model_calls: int = 0
    tokens_per_second: float | None = None   # of the last call, measured
    first_token_ms: int | None = None        # of the first call
    context_tokens: int = 0                  # the last request's input, as the provider counted it


@dataclass
class RunResult:
    text: str
    status: str = "completed"      # completed | partial
    reason: str | None = None
    tools: list[dict] = field(default_factory=list)   # {"tool", "arguments", "status"}
    usage: Usage = field(default_factory=Usage)
    model: str = ""
    verification: dict | None = None
    messages: list[dict] = field(default_factory=list)
    answer_status: str = "none"     # none | partial | answered, independent of checks of the work


class Host:
    """What the loop asks of its surroundings. Every default is safe to keep. `run` is the run's state (`Run`)."""
    product = brand.NAME             # who speaks in the notes to the model
    notes = NOTES
    streams = True                   # the answer is wanted while it is written
    any_tool = False                 # True: a call to a tool that was not offered reaches call_tool, which refuses it
    tool_failures: tuple = (Exception,)   # what call_tool may raise as a result for the model; anything else ends the run

    def emit(self, event: str, **data) -> None:
        """Something happened. Never raise from here."""

    def cancelled(self) -> bool:
        return False

    def check(self, run: Run, step: str) -> None:
        """Before every model call (step "call") and every tool (step "tool"). Raise to end the run; BudgetExceeded
        ends it with what was done so far."""

    # -- the model
    def options(self, run: Run) -> dict:
        """The options of the next model call: max_tokens, and think where the model takes it."""
        target, limits = run.target, run.spec.limits
        output = limits.local_output_tokens if target.local else limits.output_tokens
        options = {"max_tokens": min(output, max(512, target.context // 2)) if target.context else output}
        takes = target.provider.chat.__code__.co_varnames
        if target.think is not None and "think" in takes:
            options["think"] = target.think
        if target.sampling and "sampling" in takes:
            options["sampling"] = dict(target.sampling)
        return options

    def input_bound(self, run: Run, refused: bool = False) -> int | None:
        """The size in bytes above which older tool results are shortened before the next call; None for the general
        bound. refused: the model server has just said that the request was too large."""
        context, output = run.target.context, run.options.get("max_tokens", 4096)
        if refused:
            return 4_000
        if context and context < 24_000:   # a small window: the general fallback would not fit in it
            return max(4_000, (context - output) * 3)
        return local_compact_at(context, output, run.target.compact_at) if run.target.local or context else None

    def system(self, spec: RunSpec) -> str:
        """The system prompt of the next call; a host may add notes that change during the run."""
        return spec.system

    def call_model(self, run: Run, invoke) -> ProviderResult:
        """Make the call by returning invoke(). A host wraps it for a queue, a budget or tracing, and may change
        run.options first."""
        return invoke()

    def answered(self, run: Run, result: ProviderResult) -> None:
        """The model replied; the reply is not yet part of the history. Raise to end the run."""

    def recovered(self, run: Run, error: ProviderError) -> bool:
        """The host knows why the call failed and has dealt with it: the same call is made again."""
        return False

    def wait(self, run: Run, seconds: int) -> None:
        """Before the same call is made again to a busy server."""
        for _ in range(seconds * 4):
            if self.cancelled():
                raise Cancelled()
            time.sleep(0.25)

    def next_target(self, run: Run, error: ProviderError) -> Target | None:
        """Where the run goes on after a failed call, or None. Another provider family only before the first assistant
        turn: their tool-call histories differ."""
        started = any(m.get("role") == "assistant" for m in run.messages[len(run.spec.messages):])
        while run.fallbacks:
            target = run.fallbacks.pop(0)
            if not started or type(target.provider) is type(run.target.provider):
                return target
        return None

    def unfinished(self, run: Run, result: ProviderResult, cut: bool) -> str | None:
        """The model stopped without calling a tool (cut: at its output limit). A note sends it back to work; None
        takes what it wrote as its answer."""
        if result.text or run.text or run.asked_again:
            return None
        run.asked_again = True
        return self.notes["empty"]

    # -- the tools
    def before_tools(self, run: Run, calls: list[ToolCall]) -> None:
        """The calls of one turn are about to run, in order. A host may start some of them side by side."""

    def call_tool(self, call: ToolCall) -> object:
        """Run one tool and return its result as JSON-ready data; {"error": ...} when it failed or was refused.
        Permissions and approvals are decided here, never by the model."""
        return {"error": f"no tool named {call.name}"}

    def tool_text(self, call: ToolCall, output: object) -> str:
        """A tool's result as the model reads it."""
        text = output if isinstance(output, str) else json.dumps(output, ensure_ascii=False, default=str)
        return cap_tool_output(text, tail=call.name in TAIL_TOOLS)

    def after_tools(self, run: Run, texts: list[str]) -> None:
        """The results of one turn, before the model gets them; a host may add a note to the last one."""

    def out_of_calls(self, run: Run, calls: list[ToolCall]) -> str:
        """The run asked for more tool calls than it may make: the reason, as the user reads it."""
        return f"The limit of {run.spec.limits.tool_calls} tool calls was reached"

    # -- the answer
    def used(self, run: Run) -> list[dict]:
        """What the run did, {"tool", "arguments", "status"} per call: the evidence for what its answer says."""
        return run.used

    def changes(self, run: Run) -> list[dict]:
        """As used(), for changes to files: also what was done for this run elsewhere."""
        return self.used(run)

    def before_answer(self, run: Run, text: str) -> tuple[str | None, str]:
        """The answer is ready and has passed the loop's own checks. A host may check the work itself (run the project's
        tests): a note sends the model back to work, else the text is added to the answer. Called again after every note, so
        the host decides how often it sends the model back."""
        return None, ""

    def ended(self, run: Run, cause: str, reason: str, text: str, error: Exception | None) -> tuple[str, str]:
        """The run ends without a complete answer; returns the reason and the text the user gets. cause: "limit",
        "failed" (error: the model call's), "repeating", "empty", "cut" (no answer before the output limit) or
        "output" (text: the answer as far as it came)."""
        if not text:
            text = reason
            if run.evidence:
                text += "\n\nWhat was done before it stopped:\n" + "\n".join(f"- {line[:400]}" for line in run.evidence[-6:])
        return reason, text


def context_overflow(error: Exception) -> bool:
    """The model server refused the request because it is larger than the model's context window. A server error (5xx) or
    a rate limit ("too many tokens per minute") with such words is not a size refusal."""
    response = getattr(getattr(error, "__cause__", None), "response", None)
    if getattr(response, "status_code", None) not in (400, 413, 422):
        return False
    try:
        body = response.text or ""
    except Exception:  # noqa: BLE001 - a streamed or closed body
        body = ""
    text = f"{error} {body}".lower()
    return any(words in text for words in ("context window", "context length", "context size", "maximum context", "request tokens",
                                           "too many tokens", "prompt is too long"))


class Run:
    """One run while it goes on."""

    def __init__(self, spec: RunSpec, host: Host):
        self.spec, self.host, self.target = spec, host, spec.target
        self.messages = list(spec.messages)
        self.tools = spec.tools     # the host may add to it while the run goes on
        self.fallbacks = list(spec.fallbacks)
        self.options: dict = {}     # of the next model call
        self.text = ""              # the answer so far, when it comes in pieces
        self.used: list[dict] = []
        self.evidence: list[str] = []
        self.usage = Usage()
        self.began = time.monotonic()
        # Since the last model call ended (mark), the time spent in tools, questions and waits for a retry (waited): the
        # rest of the gap is the harness's own work.
        self.mark, self.waited = self.began, 0.0
        self.calls_left = spec.limits.tool_calls or 1_000_000
        self.closing, self.closing_left = False, spec.limits.closing_calls if spec.final_tool else 0
        self.detector = stuck.StuckDetector(mode=spec.stuck_mode, explore_tools=spec.roles.explore, explore_streak=spec.explore_streak)
        self.seen: dict[str, str] = {}
        self.retries = 0
        self.asked_again = self.shortened = self.warned = False
        self.trimmed_to = 0         # the size of the request after the last compaction, in bytes

    def per_kind(self, pair: tuple[int, int]) -> int:
        return pair[0] if self.target.local else pair[1]

    # -- limits
    def check(self, step: str) -> None:
        self.host.check(self, step)
        if self.host.cancelled():
            raise Cancelled()
        limits = self.spec.limits
        if limits.model_calls and self.usage.model_calls >= limits.model_calls:
            raise BudgetExceeded(f"Safety cap reached: {self.usage.model_calls} model calls in one run")
        if limits.seconds is None:
            return
        if self.target.local or not limits.seconds:
            DEADLINE.set(time.monotonic() + LOCAL_STEP_SECONDS)
            return
        DEADLINE.set(self.began + limits.seconds)
        if time.monotonic() >= self.began + limits.seconds:
            raise BudgetExceeded(f"The time limit of this run ({limits.seconds} s) was reached")

    def compact_at(self, bound: int | None) -> int | None:
        """The size above which the history is shortened before the next call.

        When the last compaction could not get down to its target (the system prompt, the tools and the calls themselves
        are not shortened), the history first grows by the step between the bound and its target again. Otherwise one more
        older result is cut before nearly every call, and the model server has to read everything after it again each time
        instead of reusing its cache. Once the model server has refused a request as too large, the bound holds again."""
        if not bound or self.shortened or self.trimmed_to <= int(bound * TRIM_TO):
            return bound
        return max(bound, self.trimmed_to + int(bound * (1 - TRIM_TO)))

    # -- model
    def ask(self) -> ProviderResult:
        host, target = self.host, self.target
        self.options = host.options(self)
        bound = host.input_bound(self)
        if compact_history(self.spec.system, self.messages, self.tools, at=self.compact_at(bound), to=int(bound * TRIM_TO) if bound else None):
            self.trimmed_to = input_bound(self.spec.system, self.messages, self.tools)
            host.emit("compacted", messages=len(self.messages))
        began, first, pieces = time.monotonic(), [], [0]

        def on_delta(kind, text):
            if not first:
                first.append(time.monotonic())
            pieces[0] += 1
            if host.cancelled():
                raise Cancelled()
            host.emit("delta", kind=kind, text=text)

        if host.streams:
            self.options["on_delta"] = on_delta
        host.emit("model_call", model=target.model, provider=target.name, local=target.local)
        self.usage.model_calls += 1
        own = max(0, round((began - self.mark - self.waited) * 1000))
        try:
            result = host.call_model(self, lambda: target.provider.chat(
                system=host.system(self.spec), messages=self.messages, tools=self.tools, model=target.model, **self.options))
        except ProviderCallNotStarted:
            raise
        except ProviderError:
            self._measure(None, began, first[0] if first else None, pieces[0], own)
            raise
        finally:
            self.mark, self.waited = time.monotonic(), 0.0
        self._account(result, began, first[0] if first else None)
        self._measure(result, began, first[0] if first else None, pieces[0], own)
        return result

    def _measure(self, result: ProviderResult | None, began: float, first: float | None, pieces: int, own: int) -> None:
        """One model call as it was measured: by the model server where it reports its own times (source "server"),
        else by this clock between the first and the last piece of the answer ("client"). What nobody measured is None,
        never an estimate. result None: the call failed. own: the harness's own work before the call, in ms."""
        target, ended = self.target, time.monotonic()
        timings = (result.timings if result else None) or {}

        def ms(value):
            return None if value is None else round(value)
        out = {"model": target.model, "provider": target.name, "local": target.local, "status": "ok" if result else "error",
               "total_ms": round((ended - began) * 1000), "ttft_ms": round((first - began) * 1000) if first else None,
               "load_ms": ms(timings.get("load_ms")), "prompt_ms": ms(timings.get("prompt_ms")), "gen_ms": ms(timings.get("gen_ms")),
               "pieces": pieces, "harness_ms": own}
        if result is not None:
            counted = result.usage_reported or bool(result.input_tokens or result.output_tokens)
            speed = self.usage.tokens_per_second
            out.update(input_tokens=result.input_tokens if counted else None, output_tokens=result.output_tokens if counted else None,
                       cached_tokens=result.cache_read_tokens or 0, gen_tps=speed,
                       gen_source=("server" if timings.get("gen_ms") else "client") if speed else None)
            if timings.get("prompt_ms") and timings.get("prompt_n"):
                out["prompt_tps"] = round(timings["prompt_n"] / timings["prompt_ms"] * 1000, 1)
            if counted and result.output_tokens and ended - began > 0.05:
                out["e2e_tps"] = round(result.output_tokens / (ended - began), 1)
            if counted and target.price and not target.local:
                out["cost"] = round((result.input_tokens * target.price[0] + result.output_tokens * target.price[1]) / 1e6, 6)
        self.host.emit("measured", **out)

    def _account(self, result, began, first) -> None:
        usage, ended = self.usage, time.monotonic()
        usage.input_tokens += result.input_tokens or 0
        usage.output_tokens += result.output_tokens or 0
        usage.cached_tokens += result.cache_read_tokens or 0
        usage.context_tokens = (result.input_tokens or 0) + (result.output_tokens or 0)
        if usage.first_token_ms is None and first:
            usage.first_token_ms = int((first - began) * 1000)
        # The server's own measurement when it gives one, else the time from the first token to the last.
        seconds = (result.timings or {}).get("gen_ms", 0) / 1000 if result.timings else (ended - first if first else 0)
        usage.tokens_per_second = round(result.output_tokens / seconds, 1) if seconds > 0.05 and result.output_tokens else None
        self.host.emit("usage", input_tokens=usage.input_tokens, output_tokens=usage.output_tokens,
                       cached_tokens=usage.cached_tokens, tokens_per_second=usage.tokens_per_second,
                       first_token_ms=usage.first_token_ms, context_tokens=usage.context_tokens,
                       context_limit=self.target.context, model_calls=usage.model_calls)

    def recover(self, exc: ProviderError) -> bool:
        """Prepare another try after a failed call; False when there is nothing left to try."""
        host, limits = self.host, self.spec.limits
        if host.recovered(self, exc):
            return True
        cause, deadline = exc.__cause__, DEADLINE.get()
        status = cause.response.status_code if isinstance(cause, httpx.HTTPStatusError) else None
        wait = self.per_kind(limits.retry_wait) * (self.retries + 1)
        if ((status in TRANSIENT or (self.target.local and status == 500)) and self.retries < self.per_kind(limits.retries)
                and (deadline is None or deadline - time.monotonic() > MIN_CALL_SECONDS + wait)):
            self.retries += 1
            host.emit("retry", cause="busy", status=status, reason=f"the model server answered {status}; trying again in {wait} s")
            waited = time.monotonic()
            host.wait(self, wait)
            self.waited += time.monotonic() - waited
            return True
        if not self.shortened and context_overflow(exc):
            self.shortened = True
            if compact_history(self.spec.system, self.messages, self.tools, at=host.input_bound(self, refused=True)):
                host.emit("retry", cause="size", status=status,
                          reason="the request was larger than the model's context; older results were shortened")
                return True
        target = host.next_target(self, exc)
        if target is None:
            return False
        host.emit("fallback", failed=self.target.model, model=target.model, provider=target.name, reason=str(exc)[:300])
        self.target = target
        if not limits.retries_in_total:
            self.retries = 0
        return True

    def send_back(self, note: str, cause: str = "", reason: str = "") -> None:
        """The model goes on with a note. cause and reason tell the user about it."""
        self.messages.append({"role": "user", "content": note})
        if cause:
            self.host.emit("sent_back", cause=cause, reason=reason)

    # -- tools
    def use_tools(self, calls: list[ToolCall]) -> RunResult | None:
        """Run the calls of one turn and give the model their results. Returns the run's result when it ends here."""
        spec, host = self.spec, self.host
        offered = {tool["name"]: tool for tool in self.tools}
        if spec.repair:
            for call in calls:
                fixed = tool_repair.repair(call.name, call.arguments, offered)
                if fixed.changes:
                    call.name, call.arguments = fixed.name, fixed.arguments
                    host.emit("tool_repaired", tool=call.name, changes=fixed.changes)
        if self.detector.level >= 2 and any(call.name != spec.final_tool for call in calls):
            host.emit("loop_detected", pattern="closed", what="tools called after they were closed", level=3,
                      signature=stuck.signature_of(call_key(c.name, c.arguments) for c in calls))
            return self.partial("repeating", stuck.STOP_REASON)
        if not self.target.local and not self._admit(calls):
            return None
        host.before_tools(self, calls)
        side = {}
        if len(calls) > 1 and all(c.name in spec.parallel for c in calls):
            with ThreadPoolExecutor(max_workers=4) as pool:
                # Schedule only the first uncached read. The ordered pass below supplies
                # every call ID with a result, retrying if the first read failed.
                pending = set(self.seen)
                futures = {}
                for i, c in enumerate(calls):
                    if c.name in spec.cacheable and c.name not in spec.changes:
                        key = call_key(c.name, c.arguments)
                        if key in pending:
                            continue
                        pending.add(key)
                    futures[i] = pool.submit(copy_context().run, self._one, c, offered)
                side = {i: f.result() for i, f in futures.items()}
        texts, outcomes = [], []
        for index, call in enumerate(calls):
            self.check("tool")
            key, earlier = call_key(call.name, call.arguments), None
            if call.name in spec.cacheable and key in self.seen and index not in side:
                earlier = self.seen[key]
                output = {"reused": True, "note": "This exact call already ran in this run; use that result instead of repeating it.",
                          "result_head": earlier[:1500]}
            else:
                output = side[index] if index in side else self._one(call, offered)
            failed = isinstance(output, dict) and bool(output.get("error"))
            text = host.tool_text(call, output)
            if call.name in spec.changes:
                self.seen.clear()   # also after a failure: it may have changed something before it failed
            elif call.name in spec.cacheable and not failed:
                self.seen.setdefault(key, text)
            texts.append(text)
            outcomes.append((key, stuck.outcome_hash(earlier or text, call.arguments), failed, len(earlier or text)))
            self.evidence.append(f"{call.name}: {text[:1200]}")
        found = self.detector.observe(outcomes)
        if found:
            texts[-1] += "\n" + stuck.note_for(found, spec.final_tool, host.product)
            host.emit("loop_detected", pattern=found.pattern, what=found.what, level=found.level, signature=found.signature)
            if found.level >= 2:
                self._close_tools()
        host.after_tools(self, texts)
        if not self.target.local and not self.warned and not self.closing and self.calls_left <= spec.limits.warn_at:
            self.warned = True
            texts[-1] += "\n" + host.notes["few_calls"].format(left=self.calls_left)
        self.messages.extend(self.target.provider.tool_result_messages(calls, texts))
        return None

    def _close_tools(self) -> None:
        self.tools = [tool for tool in self.tools if tool["name"] == self.spec.final_tool]

    def _admit(self, calls: list[ToolCall]) -> bool:
        """Count the calls against the run's limit. When it is used up, a run with a final tool gets one closing turn, so
        work that is done is not lost on the last searches; False then: these calls were answered but not run."""
        final = self.spec.final_tool
        if self.closing:
            if len(calls) > self.closing_left or any(call.name != final for call in calls):
                raise BudgetExceeded(self.host.out_of_calls(self, calls))
            self.closing_left -= len(calls)
            return True
        if len(calls) <= self.calls_left:
            self.calls_left -= len(calls)
            return True
        reason = self.host.out_of_calls(self, calls)
        if not self.closing_left:
            raise BudgetExceeded(reason)
        self.closing = True
        self._close_tools()
        note = self.host.notes["closing"].format(tool=final)
        self.messages.extend(self.target.provider.tool_result_messages(calls, [note] * len(calls)))
        return False

    def _one(self, call: ToolCall, offered: dict) -> object:
        began = time.monotonic()
        self.host.emit("tool_started", id=call.id, tool=call.name, arguments=call.arguments)
        if call.name not in offered and not self.host.any_tool:
            output = {"error": f"no tool named {call.name!r} is available", "available": sorted(offered)}
        elif not isinstance(call.arguments, dict):
            output = {"error": "the arguments must be an object"}
        else:
            try:
                output = self.host.call_tool(call)
            except (Cancelled, BudgetExceeded):
                raise
            except self.host.tool_failures as exc:   # a broken tool is a result the model can react to
                output = {"error": f"{type(exc).__name__}: {exc}"}
        failed = isinstance(output, dict) and bool(output.get("error"))
        status = (output.get("status") if failed else None) or ("failed" if failed else "executed")
        self.used.append({"tool": call.name, "arguments": call.arguments, "status": status})
        self.host.emit("tool_finished", id=call.id, tool=call.name, status=status, output=output,
                       ms=int((time.monotonic() - began) * 1000))
        return output

    def partial(self, cause: str, reason: str, text: str = "", error: Exception | None = None) -> RunResult:
        answer_status = "partial" if text.strip() else "none"
        reason, text = self.host.ended(self, cause, reason, text, error)
        return self.result(text, status="partial", reason=reason, answer_status=answer_status)

    def result(self, text, **kw) -> RunResult:
        return RunResult(text, tools=self.used, usage=self.usage, model=self.target.model, messages=self.messages, **kw)


def run(spec: RunSpec, host: Host) -> RunResult:
    """Run until the model has answered. Raises Cancelled, or ProviderError when no model could be reached and nothing
    had been done; every other ending is a RunResult (but see RunSpec.keep_partial). What else a host raises ends the
    run and comes out here."""
    state = Run(spec, host)
    token = DEADLINE.set(DEADLINE.get() if spec.limits.seconds is None else None)
    try:
        return _run(state)
    except BudgetExceeded as exc:
        if not spec.keep_partial:
            raise
        return state.partial("limit", str(exc))
    finally:
        DEADLINE.reset(token)


def _run(state: Run) -> RunResult:
    spec, host = state.spec, state.host
    truncated = continued = 0
    claim_checked = False
    while True:
        state.check("call")
        try:
            result = state.ask()
        except ProviderCallNotStarted as exc:
            raise BudgetExceeded(str(exc)) from exc
        except StreamInterrupted as exc:
            if not spec.keep_partial:
                raise
            return state.partial("failed", str(exc), state.text + exc.text, error=exc)
        except ProviderError as exc:
            host.emit("discard")   # what was streamed of the failed answer is not part of the result
            if state.recover(exc):
                continue
            if spec.keep_partial and state.evidence:
                return state.partial("failed", f"The model call failed: {exc}", error=exc)
            raise
        if result.error_message:
            host.emit("discard")
            if CUT_CALL in result.error_message and truncated < CUT_CALL_RETRIES:
                truncated += 1
                # An assistant turn first: some providers refuse a user turn right after a tool result.
                state.messages.append({"role": "assistant", "content": "(My previous reply was cut off.)"})
                state.send_back(host.notes["truncated"], "truncated", "A tool call was cut off at the output limit; asking for smaller calls")
                continue
            raise ProviderError(result.error_message)
        if not spec.limits.retries_in_total:
            state.retries = 0
        host.answered(state, result)
        state.messages.append(result.assistant_message)
        if result.stop_reason == "tool_use" and result.tool_calls:
            state.text = ""   # the work goes on: what was written before it is not the answer
            working = time.monotonic()
            ended = state.use_tools(result.tool_calls)
            state.waited += time.monotonic() - working
            if ended:
                return ended
            continue
        cut = result.stop_reason in ("max_tokens", "length")
        if note := host.unfinished(state, result, cut):
            state.send_back(note)
            continue
        text = state.text + (result.text or "")
        if not text:
            if cut:
                return state.partial("cut", "The model ran out of output before it answered")
            return state.partial("empty", "The model returned no answer")
        # Not after a cut turn that also holds tool calls: a provider refuses a user turn while those have no result.
        if cut and result.text and not result.tool_calls and continued < state.per_kind(spec.limits.continuations):
            continued += 1
            state.text = text
            state.send_back(host.notes["continue"], "cut", "The answer is long; asking the model to go on")
            continue
        state.text, continued = "", 0
        if cut:
            return state.partial("output", "The model's output limit was reached", text)
        answer_status = "answered" if text.strip() else "none"
        if spec.check_claims and claims.unsupported(text, changes := host.changes(state), spec.roles):
            host.emit("answer_check", check="claims", round=1 + claim_checked,
                      what="The answer says files were changed, but no tool changed any")
            if not claim_checked:
                claim_checked = True
                host.emit("discard")
                state.send_back(host.notes["claims"])
                continue
            note = claims.correction(changes, spec.roles, host.product)
            host.emit("delta", kind="text", text=note)
            text += note
        verdict = None
        if spec.verify is not None and not verification.own_work(used := host.used(state), spec.roles):
            seen = verification.evidence(state.messages, used, spec.roles)
            if note := verification.review(spec.verify, text, seen, spec.roles):
                host.emit("answer_check", check=spec.verify.mode, round=spec.verify.checks, what=verification.doubt(text, seen))
                host.emit("discard")
                state.send_back(note)
                continue
            verdict = verification.uncertainty(spec.verify, text, seen)
        note, more = host.before_answer(state, text)
        if note:
            host.emit("discard")
            state.send_back(note)
            continue
        if more:
            host.emit("delta", kind="text", text=more)
            text += more
        return state.result(text, verification=verdict, answer_status=answer_status)
