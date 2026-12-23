"""The tools an assistant can use, and the one place a call passes before it runs."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from xnloom.permissions import policy


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    parameters: dict
    run: Callable                # run(context, **arguments) -> JSON-ready data
    kind: str = policy.READ      # what the permission policy decides on
    detail: Callable = lambda a: ""          # the path(s), command or host the policy looks at
    preview: Callable | None = None          # what the user sees before allowing it (a diff); preview(context, **arguments)
    source: str = "built-in"
    settle: Callable | None = None           # settle(context, arguments): the arguments made exact before anyone is asked, so what is allowed is what runs

    def schema(self) -> dict:
        return {"name": self.name, "description": self.description, "parameters": self.parameters}


@dataclass
class ToolContext:
    """What a running tool may touch."""
    workspace: Path | None = None
    policy: policy.Policy = field(default_factory=policy.Policy)
    cancelled: Callable = lambda: False
    emit: Callable = lambda event, **data: None
    memory: object = None
    skills: object = None
    scope: dict = field(default_factory=dict)      # the session, workspace and assistant a memory belongs to
    search: Callable | None = None           # words -> results, from the search service the person chose
    found: set = field(default_factory=set)  # the addresses web search gave in this run: reading one of them is not asked about
    delegate: Callable | None = None
    open_folder: Callable | None = None     # what opens a folder for the session, and for the rest of this run
    embed: Callable | None = None           # texts -> vectors, from the embedding model the person chose; None: there is none
    embed_model: str | None = None          # its name, so that vectors of different models are never compared
    index: Path | None = None               # the database of search by meaning
    pictures: Callable | None = None        # () -> the image client of the model the person chose; None: no pictures
    attached: list = field(default_factory=list)   # the pictures attached to the user's message: {"media_type", "data"}


def parameters(required: tuple = (), **props) -> dict:
    """A JSON schema from name=(type, description) pairs."""
    return {"type": "object", "required": list(required), "additionalProperties": False,
            "properties": {name: {"type": kind, "description": text} for name, (kind, text) in props.items()}}


def check(tool: Tool, arguments: dict) -> str | None:
    """Why the arguments do not fit the tool's declared parameters, or None."""
    props = tool.parameters.get("properties") or {}
    if missing := [k for k in tool.parameters.get("required") or () if arguments.get(k) is None]:
        return f"missing argument: {', '.join(missing)}"
    if tool.parameters.get("additionalProperties") is False and (unknown := set(arguments) - set(props)):
        return f"unknown argument: {', '.join(sorted(unknown))}; known: {', '.join(props)}"
    types = {"string": str, "integer": int, "number": (int, float), "boolean": bool, "array": list, "object": dict}
    for key, value in arguments.items():
        want = types.get((props.get(key) or {}).get("type"))
        if value is not None and want and (not isinstance(value, want) or (isinstance(value, bool) and want is not bool)):
            return f"{key} must be {props[key]['type']}"
        if "enum" in (props.get(key) or {}) and value not in props[key]["enum"]:
            return f"{key} must be one of {props[key]['enum']}"
    return None


def page(url) -> str:
    """An address as search results and web_fetch are compared: without the part after #."""
    return str(url or "").split("#", 1)[0].strip()


def _decide(tool: Tool, context: ToolContext, arguments: dict) -> policy.Decision:
    detail = tool.detail(arguments)
    details = detail if isinstance(detail, list) else [detail]
    if tool.kind == policy.RUN and detail == []:
        return policy.Decision(policy.ALLOW)    # a tool that can run commands, and this time runs none
    if context.workspace and tool.kind in (policy.READ, policy.EDIT):
        # Decide on the real file: a link named "notes" may point at .env.
        root = context.workspace.resolve()
        details = [policy.inside(root, d).relative_to(root).as_posix() if d else "" for d in details]
    if tool.name == "web_fetch" and page(arguments.get("url")) in context.found and context.policy.mode != "read":
        # The search the person chose gave this exact address; a page cannot steer the assistant to send words elsewhere.
        return policy.Decision(policy.ALLOW)
    found = [context.policy.decide(tool.kind, d) for d in details or [""]]
    return max(found, key=lambda d: (policy.ALLOW, policy.ASK, policy.DENY).index(d.verdict))


def call(tool: Tool, context: ToolContext, arguments: dict, ask: Callable) -> object:
    """Check, ask when needed, run. ask(tool, arguments, decision, preview) returns True, or a reason it was refused."""
    if problem := check(tool, arguments):
        return {"error": problem}
    arguments = {k: v for k, v in arguments.items() if v is not None}
    if tool.settle:
        try:
            arguments = tool.settle(context, arguments)
        except (ValueError, PermissionError) as exc:
            return {"error": str(exc)}
    try:
        decision = _decide(tool, context, arguments)
    except PermissionError as exc:
        return {"error": str(exc), "status": "denied"}
    if decision.verdict == policy.DENY:
        return {"error": f"Not allowed: {decision.reason}", "status": "denied"}
    if decision.verdict == policy.ASK:
        preview = tool.preview(context, **arguments) if tool.preview else None
        answer = ask(tool, arguments, decision, preview)
        if answer is not True:
            return {"error": f"The user did not allow this{': ' + answer if answer else ''}. Do not try it another way.", "status": "denied"}
    return tool.run(context, **arguments)
