"""Repair small-model tool calls before they run.

Local open-weight models often get a tool call almost right: "42" for an integer, "true" for a boolean, a JSON object
or array written as a string, one value where the schema wants a list, "null" for an optional value, `Path` for
`path`, or the tool name with another case or a prefix (`functions.read_file`). Unrepaired, such a call fails the
argument check and costs a model round to retry. Hermes Agent (tools/arg_coercion.py) and
opencode (tool-input-repair.ts) repair these before execution; this is our own implementation of the same rules
(ideas only, no code copied).

Rules, each only when the target is unambiguous:
* tool name: an offered tool that matches after removing a namespace prefix, case and '-' vs '_';
* arguments given as a JSON string -> the object; None -> {};
* argument keys: a key that matches exactly one declared property case-insensitively (and that property is absent);
* values by the declared type (a single type, or one type plus "null"): integer, number, boolean, array (JSON string or
  a single value of the item type), object (JSON string), string (a number or boolean written without quotes);
* "null"/"None"/"" for an optional, non-string property is dropped.
Nothing is invented: a value that does not convert stays as it was and the normal check reports it.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

_PREFIX = re.compile(r"^(?:functions|function|tools|tool|default_api)[.:/]+", re.IGNORECASE)
_NULLS = {"null", "none", "nil", "undefined", ""}
_TRUE, _FALSE = {"true", "yes", "1", "on"}, {"false", "no", "0", "off"}


@dataclass
class Repaired:
    name: str
    arguments: object
    changes: list = field(default_factory=list)


def _norm(name: str) -> str:
    return _PREFIX.sub("", str(name or "")).strip().lower().replace("-", "_").replace(" ", "_")


def _params(schema: dict | None) -> dict:
    if not isinstance(schema, dict):
        return {}
    params = schema.get("parameters") or schema.get("input_schema") or {}
    return params if isinstance(params, dict) else {}


def _kind(spec) -> str | None:
    kind = spec.get("type") if isinstance(spec, dict) else None
    if isinstance(kind, list):
        rest = [k for k in kind if k != "null"]
        return rest[0] if len(rest) == 1 else None
    return kind if isinstance(kind, str) else None


def _json(text: str, want: type):
    try:
        value = json.loads(text)
    except (ValueError, TypeError):
        return None
    return value if isinstance(value, want) else None


def _coerce(value, spec):
    """(new value, True) when the value was converted to the declared type, else (value, False)."""
    kind = _kind(spec)
    if kind == "integer" and isinstance(value, str) and re.fullmatch(r"\s*-?\d+\s*", value):
        return int(value), True
    if kind == "integer" and isinstance(value, float) and value.is_integer():
        return int(value), True
    if kind == "number" and isinstance(value, str) and re.fullmatch(r"\s*-?\d+(\.\d+)?\s*", value):
        number = float(value)
        return (int(number) if number.is_integer() and "." not in value else number), True
    if kind == "boolean" and isinstance(value, str) and value.strip().lower() in _TRUE | _FALSE:
        return value.strip().lower() in _TRUE, True
    if kind == "boolean" and isinstance(value, int) and not isinstance(value, bool) and value in (0, 1):
        return bool(value), True
    if kind == "array" and isinstance(value, str):
        parsed = _json(value, list) if value.strip().startswith("[") else None
        if parsed is not None:
            return parsed, True
        item = _kind(spec.get("items") or {}) if isinstance(spec, dict) else None
        if item in (None, "string") and value.strip():
            return [value], True
        return value, False
    if kind == "array" and isinstance(value, (int, float)) and not isinstance(value, bool):
        item = _kind(spec.get("items") or {})
        if item in ("integer", "number"):
            return [value], True
    if kind == "object" and isinstance(value, str) and value.strip().startswith("{"):
        parsed = _json(value, dict)
        if parsed is not None:
            return parsed, True
    if kind == "string" and isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value), True
    if kind == "string" and isinstance(value, bool):
        return ("true" if value else "false"), True
    return value, False


def repair(name: str, arguments, offered: dict[str, dict]) -> Repaired:
    """The call as it should run, with what was changed (empty when nothing was). `offered`: tool name -> schema."""
    out = Repaired(name, arguments)
    if name not in offered:
        matches = [tool for tool in offered if _norm(tool) == _norm(name)]
        if len(matches) == 1:
            out.name = matches[0]
            out.changes.append(f"tool name {name!r} -> {matches[0]!r}")
    if out.arguments is None:
        out.arguments = {}
        out.changes.append("missing arguments -> {}")
    elif isinstance(out.arguments, str):
        parsed = _json(out.arguments, dict) if out.arguments.strip() else {}
        if parsed is not None:
            out.arguments = parsed
            out.changes.append("arguments given as text -> object")
    params = _params(offered.get(out.name))
    props = params.get("properties") or {}
    if not isinstance(out.arguments, dict) or not isinstance(props, dict) or not props:
        return out
    args = dict(out.arguments)
    lower = {}
    for prop in props:
        lower.setdefault(prop.lower(), []).append(prop)
    for key in list(args):
        if key in props:
            continue
        target = lower.get(str(key).lower(), [])
        if len(target) == 1 and target[0] not in args:
            args[target[0]] = args.pop(key)
            out.changes.append(f"argument {key!r} -> {target[0]!r}")
    required = set(params.get("required") or ())
    for key, spec in props.items():
        if key not in args:
            continue
        value = args[key]
        if (isinstance(value, str) and value.strip().lower() in _NULLS and key not in required
                and _kind(spec) not in ("string", None)):
            del args[key]
            out.changes.append(f"{key}: empty placeholder dropped")
            continue
        new, changed = _coerce(value, spec)
        if changed:
            args[key] = new
            out.changes.append(f"{key}: {type(value).__name__} -> {type(new).__name__}")
    out.arguments = args
    return out

