"""Run one bounded agent task: provider call, output validation, deterministic fallback.

The provider only returns data. Whatever it returns must parse into the task's output schema;
otherwise the attempt fails. On the last attempt, a step with a ``fallback`` uses the
deterministic implementation instead of failing.
"""

from __future__ import annotations

import logging
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Protocol

from pydantic import ValidationError

from app.core.config import get_settings
from app.engine.errors import PermanentError, TransientError
from app.llm.deterministic import IMPLEMENTATIONS, MOCK_FOR_TASK, TaskInputError
from app.workflows.schemas import OUTPUT_SCHEMAS, TASKS


class ProviderUnavailable(Exception):
    """Network error, timeout, rate limit, 5xx: worth retrying."""


class InvalidOutput(Exception):
    """The provider answered, but not with data that matches the schema."""


@dataclass(frozen=True)
class ProviderReply:
    data: Any
    input_tokens: int = 0
    output_tokens: int = 0


class Provider(Protocol):
    name: str
    model: str

    def run(
        self,
        task: str,
        inputs: dict[str, Any],
        output_schema: dict[str, Any],
        timeout: float = 60.0,
    ) -> ProviderReply: ...


class MockProvider:
    """Deterministic, offline. Answers each task with its rule-based implementation."""

    name = "mock"
    model = "deterministic-v1"

    def run(
        self,
        task: str,
        inputs: dict[str, Any],
        output_schema: dict[str, Any],
        timeout: float = 60.0,
    ) -> ProviderReply:
        return ProviderReply(IMPLEMENTATIONS[MOCK_FOR_TASK[task]](inputs))


@dataclass(frozen=True)
class TaskResult:
    output: dict[str, Any]
    provider: str
    model: str
    used_fallback: bool
    provider_called: bool
    input_tokens: int
    output_tokens: int
    latency_ms: int
    fallback_reason: str | None = None


logger = logging.getLogger(__name__)
_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="agent-task")


def _validate(task: str, data: Any) -> dict[str, Any]:
    model = OUTPUT_SCHEMAS[TASKS[task].output_schema]
    try:
        return model.model_validate(data).model_dump(mode="json")
    except ValidationError as exc:
        raise InvalidOutput(f"output does not match {TASKS[task].output_schema}: {exc}") from None


def _fallback(name: str, task: str, inputs: dict[str, Any]) -> dict[str, Any]:
    try:
        return _validate(task, IMPLEMENTATIONS[name](inputs))
    except TaskInputError as exc:
        raise PermanentError(f"fallback {name}: {exc}") from None
    except InvalidOutput as exc:  # a bug in a rule; never silently accepted
        raise PermanentError(f"fallback {name}: {exc}") from None


def run_agent_task(
    provider: Provider,
    task: str,
    inputs: dict[str, Any],
    *,
    fallback: str | None,
    timeout_seconds: float,
    last_attempt: bool,
) -> TaskResult:
    spec = TASKS[task]
    schema = OUTPUT_SCHEMAS[spec.output_schema].model_json_schema()
    start = time.perf_counter()
    reason: str
    try:
        future = _pool.submit(provider.run, task, inputs, schema, timeout_seconds)
        reply = future.result(timeout=timeout_seconds + 1)
        output = _validate(task, reply.data)
        _log(provider, task, start, reply.input_tokens, reply.output_tokens, None, inputs)
        return TaskResult(
            output=output,
            provider=provider.name,
            model=provider.model,
            used_fallback=False,
            provider_called=True,
            input_tokens=reply.input_tokens,
            output_tokens=reply.output_tokens,
            latency_ms=int((time.perf_counter() - start) * 1000),
        )
    except TaskInputError as exc:
        raise PermanentError(f"task {task}: {exc}") from None
    except FutureTimeout:
        reason = f"provider timed out after {timeout_seconds}s"
    except ProviderUnavailable as exc:
        reason = f"provider unavailable: {exc}"
    except InvalidOutput as exc:
        reason = str(exc)

    _log(provider, task, start, 0, 0, reason, inputs)
    if fallback and last_attempt:
        output = _fallback(fallback, task, inputs)
        return TaskResult(
            output=output,
            provider=provider.name,
            model=provider.model,
            used_fallback=True,
            provider_called=True,
            input_tokens=0,
            output_tokens=0,
            latency_ms=int((time.perf_counter() - start) * 1000),
            fallback_reason=reason,
        )
    raise TransientError(reason)


def _log(
    provider: Provider,
    task: str,
    start: float,
    input_tokens: int,
    output_tokens: int,
    error: str | None,
    inputs: dict[str, Any],
) -> None:
    """Provider, model, latency and token counts. The prompt content is not logged unless
    LLM_LOG_CONTENT=true (and even then the log formatter redacts personal data)."""
    extra: dict[str, Any] = {
        "provider": provider.name,
        "model": provider.model,
        "task": task,
        "latency_ms": int((time.perf_counter() - start) * 1000),
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "error": error,
    }
    if get_settings().llm_log_content:
        extra["inputs"] = inputs
    logger.info("llm call", extra=extra)


@lru_cache
def _anthropic() -> Provider:
    from app.llm.anthropic_provider import AnthropicProvider

    return AnthropicProvider(get_settings())


def get_provider() -> Provider:
    """The configured provider: ``mock`` (default, offline) or ``anthropic``."""
    if get_settings().llm_provider == "anthropic":
        return _anthropic()
    return MockProvider()
