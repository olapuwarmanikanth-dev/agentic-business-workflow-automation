"""Run one bounded agent task: provider call, output validation, deterministic fallback.

The provider only returns data. Whatever it returns must parse into the task's output schema;
otherwise the attempt fails. On the last attempt, a step with a ``fallback`` uses the
deterministic implementation instead of failing.
"""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass
from typing import Any, Protocol

from pydantic import ValidationError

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
        self, task: str, inputs: dict[str, Any], output_schema: dict[str, Any]
    ) -> ProviderReply: ...


class MockProvider:
    """Deterministic, offline. Answers each task with its rule-based implementation."""

    name = "mock"
    model = "deterministic-v1"

    def run(
        self, task: str, inputs: dict[str, Any], output_schema: dict[str, Any]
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
        reply = _pool.submit(provider.run, task, inputs, schema).result(timeout=timeout_seconds)
        output = _validate(task, reply.data)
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


def get_provider() -> Provider:
    """The configured provider. Phase 4 adds the Anthropic adapter."""
    return MockProvider()
