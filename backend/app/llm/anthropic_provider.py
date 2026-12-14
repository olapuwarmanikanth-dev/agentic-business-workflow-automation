"""Anthropic provider (optional; ``LLM_PROVIDER=anthropic``).

One Messages API call per task attempt: fixed system prompt, the input as JSON data, structured
output constrained to the task's schema, no tools. Retries are the engine's job (with backoff
and a deterministic fallback), so the SDK's own retries are off.
"""

from __future__ import annotations

import copy
import json
from typing import Any

from app.core.config import Settings
from app.llm.prompts import system_prompt
from app.llm.runner import InvalidOutput, ProviderReply, ProviderUnavailable

FALLBACK_BETA = "server-side-fallback-2026-07-01"
# Keywords that structured outputs do not accept; Pydantic still enforces them on the answer.
_UNSUPPORTED = {
    "minimum",
    "maximum",
    "exclusiveMinimum",
    "exclusiveMaximum",
    "multipleOf",
    "minLength",
    "maxLength",
    "pattern",
    "minItems",
    "maxItems",
    "uniqueItems",
    "default",
    "title",
}
_KV_ITEMS = {
    "type": "object",
    "properties": {
        "name": {"type": "string"},
        "value": {
            "anyOf": [{"type": "string"}, {"type": "number"}, {"type": "boolean"}, {"type": "null"}]
        },
    },
    "required": ["name", "value"],
    "additionalProperties": False,
}


def _strip(node: Any) -> Any:
    if isinstance(node, dict):
        return {k: _strip(v) for k, v in node.items() if k not in _UNSUPPORTED}
    if isinstance(node, list):
        return [_strip(v) for v in node]
    return node


def provider_schema(schema: dict[str, Any]) -> tuple[dict[str, Any], set[str]]:
    """Make a Pydantic JSON schema acceptable to structured outputs.

    Free-form objects (``dict[str, Any]``, e.g. ``next_action.args``) cannot be expressed with
    ``additionalProperties: false``; they are sent as arrays of ``{name, value}`` pairs and
    converted back by ``restore``. Returns the schema and the names of converted properties.
    """
    out = _strip(copy.deepcopy(schema))
    converted: set[str] = set()
    for name, prop in out.get("properties", {}).items():
        if prop.get("type") == "object" and "properties" not in prop:
            out["properties"][name] = {"type": "array", "items": _KV_ITEMS}
            converted.add(name)
    return out, converted


def restore(data: Any, converted: set[str]) -> Any:
    if not isinstance(data, dict):
        return data
    for name in converted:
        pairs = data.get(name)
        if isinstance(pairs, list):
            data[name] = {
                p["name"]: p.get("value")
                for p in pairs
                if isinstance(p, dict) and isinstance(p.get("name"), str)
            }
    return data


class AnthropicProvider:
    name = "anthropic"

    def __init__(self, settings: Settings, client: Any | None = None) -> None:
        self.model = settings.anthropic_model
        self.max_tokens = settings.anthropic_max_tokens
        if client is None:
            try:
                import anthropic
            except ImportError as exc:  # pragma: no cover - depends on install extras
                raise RuntimeError(
                    "LLM_PROVIDER=anthropic needs the optional 'ai' extra (pip install .[ai])"
                ) from exc
            key = settings.anthropic_api_key
            # Without an explicit key the SDK resolves credentials from its environment.
            client = (
                anthropic.Anthropic(api_key=key.get_secret_value(), max_retries=0)
                if key
                else anthropic.Anthropic(max_retries=0)
            )
        self._client: Any = client

    def run(
        self,
        task: str,
        inputs: dict[str, Any],
        output_schema: dict[str, Any],
        timeout: float = 60.0,
    ) -> ProviderReply:
        import anthropic

        schema, converted = provider_schema(output_schema)
        body = json.dumps(inputs, sort_keys=True, ensure_ascii=False, default=str)
        try:
            resp = self._client.beta.messages.create(
                model=self.model,
                max_tokens=self.max_tokens,
                betas=[FALLBACK_BETA],
                fallbacks="default",
                system=system_prompt(task),
                output_config={
                    "effort": "low",
                    "format": {"type": "json_schema", "schema": schema},
                },
                messages=[{"role": "user", "content": f"<task_input>\n{body}\n</task_input>"}],
                timeout=timeout,
            )
        except anthropic.RateLimitError:
            raise ProviderUnavailable("rate limited") from None
        except anthropic.AuthenticationError:
            raise ProviderUnavailable("credentials are missing or invalid") from None
        except anthropic.APITimeoutError:
            raise ProviderUnavailable("request timed out") from None
        except anthropic.APIStatusError as exc:
            raise ProviderUnavailable(f"HTTP {exc.status_code}") from None
        except anthropic.APIConnectionError:
            raise ProviderUnavailable("could not reach the provider") from None

        usage = getattr(resp, "usage", None)
        tokens = (
            int(getattr(usage, "input_tokens", 0) or 0),
            int(getattr(usage, "output_tokens", 0) or 0),
        )
        if resp.stop_reason == "refusal":
            raise InvalidOutput("the model declined this input")
        if resp.stop_reason == "max_tokens":
            raise InvalidOutput("the answer was cut off (max_tokens)")
        text = next((b.text for b in resp.content if getattr(b, "type", None) == "text"), None)
        if not text:
            raise InvalidOutput("the model returned no answer")
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            raise InvalidOutput("the answer is not valid JSON") from None
        return ProviderReply(restore(data, converted), *tokens)
