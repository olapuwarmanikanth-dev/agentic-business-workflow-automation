"""Resolve ``$.`` references against a run's context and evaluate step guards.

The context is ``{"trigger": <input>, "steps": {<step_id>: {"output": <output or None>}}}``.
There is no expression language: only path lookups and the fixed guard operators.
"""

from __future__ import annotations

from typing import Any

from app.engine.errors import PermanentError
from app.workflows.definition import Condition, is_ref, parse_ref


class _Missing:
    def __repr__(self) -> str:
        return "MISSING"


MISSING: Any = _Missing()


def lookup(ref: str, ctx: dict[str, Any]) -> Any:
    parsed = parse_ref(ref)
    if parsed.source == "trigger":
        node: Any = ctx.get("trigger")
    else:
        step = ctx.get("steps", {}).get(parsed.step_id)
        node = step.get("output") if step else None
    for part in parsed.path:
        if isinstance(node, dict) and part in node:
            node = node[part]
        else:
            return MISSING
    return MISSING if node is None and parsed.path else node


def resolve(value: Any, ctx: dict[str, Any], where: str = "value") -> Any:
    """Replace every reference in a JSON value. A missing reference is a permanent error."""
    if is_ref(value):
        found = lookup(value, ctx)
        if found is MISSING:
            raise PermanentError(f"{where}: reference {value} has no value")
        return found
    if isinstance(value, dict):
        return {k: resolve(v, ctx, f"{where}.{k}") for k, v in value.items()}
    if isinstance(value, list):
        return [resolve(v, ctx, f"{where}[{i}]") for i, v in enumerate(value)]
    return value


def resolve_optional(value: Any, ctx: dict[str, Any]) -> Any:
    """Like ``resolve`` but drops object keys whose reference has no value (optional inputs)."""
    if is_ref(value):
        found = lookup(value, ctx)
        return None if found is MISSING else found
    if isinstance(value, dict):
        out = {k: resolve_optional(v, ctx) for k, v in value.items()}
        return {k: v for k, v in out.items() if v is not None}
    if isinstance(value, list):
        return [resolve_optional(v, ctx) for v in value]
    return value


def _number(v: Any) -> float | None:
    if isinstance(v, bool) or not isinstance(v, int | float):
        return None
    return float(v)


def evaluate(cond: Condition, ctx: dict[str, Any]) -> bool:
    """Guards treat a missing value as 'not there': eq/in/gte/lte are false, ne/not_in true."""
    actual = lookup(cond.path, ctx)
    missing = actual is MISSING
    match cond.op:
        case "exists":
            return not missing
        case "eq":
            return not missing and actual == cond.value
        case "ne":
            return missing or actual != cond.value
        case "in":
            return not missing and actual in cond.value
        case "not_in":
            return missing or actual not in cond.value
        case "gte" | "lte":
            a, b = _number(actual), _number(cond.value)
            if a is None or b is None:
                return False
            return a >= b if cond.op == "gte" else a <= b
    return False  # pragma: no cover - Condition restricts op
