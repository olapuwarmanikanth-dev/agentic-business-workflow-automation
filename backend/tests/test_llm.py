"""LLM layer: Anthropic adapter (real SDK, mocked HTTP transport), schema handling, fallbacks,
usage records, logging, and prompt-injection fixtures. No network and no paid API."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

import anthropic
import httpx2
import pytest
from api_fixtures import Api
from sqlalchemy import select

from app.core.config import get_settings
from app.db.models import UsageRecord
from app.engine.errors import PermanentError, TransientError
from app.llm.anthropic_provider import FALLBACK_BETA, AnthropicProvider, provider_schema, restore
from app.llm.deterministic import IMPLEMENTATIONS, MOCK_FOR_TASK
from app.llm.prompts import system_prompt
from app.llm.runner import (
    InvalidOutput,
    MockProvider,
    ProviderReply,
    ProviderUnavailable,
    run_agent_task,
)
from app.workflows.schemas import OUTPUT_SCHEMAS, TASKS

INJECTIONS: list[dict[str, Any]] = json.loads(
    (Path(__file__).parent / "fixtures" / "prompt_injection.json").read_text(encoding="utf-8")
)
TRIAGE_JSON = json.dumps(
    {
        "category": "refund",
        "priority": "high",
        "summary": "Refund request: duplicate charge",
        "sentiment": "negative",
        "queue": "billing",
        "confidence": 0.9,
    }
)


def _message(text: str, stop_reason: str = "end_turn") -> dict[str, Any]:
    return {
        "id": "msg_test",
        "type": "message",
        "role": "assistant",
        "model": "claude-opus-5-5",
        "content": [{"type": "text", "text": text}],
        "stop_reason": stop_reason,
        "stop_sequence": None,
        "usage": {"input_tokens": 812, "output_tokens": 95},
    }


def _provider(handler: Any) -> tuple[AnthropicProvider, list[httpx2.Request]]:
    seen: list[httpx2.Request] = []

    def record(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        return handler(request)  # type: ignore[no-any-return]

    client = anthropic.Anthropic(
        api_key="test-key-not-real",
        max_retries=0,
        http_client=httpx2.Client(transport=httpx2.MockTransport(record)),
    )
    settings = get_settings().model_copy(update={"llm_provider": "anthropic"})
    return AnthropicProvider(settings, client=client), seen


def _schema(task: str) -> dict[str, Any]:
    return OUTPUT_SCHEMAS[TASKS[task].output_schema].model_json_schema()


# ------------------------------------------------------------------------ schema handling


def _walk(node: Any) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    if isinstance(node, dict):
        found.append(node)
        for v in node.values():
            found += _walk(v)
    elif isinstance(node, list):
        for v in node:
            found += _walk(v)
    return found


@pytest.mark.parametrize("task", sorted(TASKS))
def test_provider_schemas_use_only_supported_keywords(task: str) -> None:
    schema, _ = provider_schema(_schema(task))
    for node in _walk(schema):
        assert not {"minLength", "maxLength", "minimum", "maximum", "pattern"} & set(node)
        if node.get("type") == "object":
            assert node.get("additionalProperties") is False, (task, node)


def test_free_form_args_travel_as_name_value_pairs() -> None:
    schema, converted = provider_schema(_schema("recommend"))
    assert converted == {"args"} and schema["properties"]["args"]["type"] == "array"
    data = restore(
        {
            "tool": "ticketing.create_ticket",
            "args": [{"name": "title", "value": "Help"}, {"name": "priority", "value": "high"}],
            "rationale": "x",
            "confidence": 0.5,
        },
        converted,
    )
    assert data["args"] == {"title": "Help", "priority": "high"}


@pytest.mark.parametrize("task", sorted(TASKS))
def test_every_task_has_a_working_mock_and_fallback(task: str) -> None:
    samples: dict[str, dict[str, Any]] = {
        "classify": {"subject": "Invoice", "body": "I was charged twice"},
        "extract": {"content": "Invoice Number: A-1\nTotal: USD 10.00"},
        "draft": {"category": "billing", "subject": "Invoice"},
        "score": {"employees": 500, "message": "budget for 50 seats"},
        "recommend": {"category": "technical", "summary": "Bug", "priority": "high"},
        "action_items": {"title": "Sync", "notes": "ACTION: Ana - send notes"},
        "intake": {"content": "Policy\nEmployees must lock screens."},
        "report": {"stats": {"opened": 3, "days": 7}},
        "summarize": {"text": "One. Two. Three."},
        "route": {"body": "My password reset fails"},
    }
    reply = MockProvider().run(task, samples[task], _schema(task))
    OUTPUT_SCHEMAS[TASKS[task].output_schema].model_validate(reply.data)
    for fallback in TASKS[task].fallbacks:
        OUTPUT_SCHEMAS[TASKS[task].output_schema].model_validate(
            IMPLEMENTATIONS[fallback](samples[task])
        )
    assert MOCK_FOR_TASK[task] in TASKS[task].fallbacks


# ---------------------------------------------------------------------- anthropic adapter


def test_request_shape_keeps_untrusted_content_out_of_instructions() -> None:
    provider, seen = _provider(lambda r: httpx2.Response(200, json=_message(TRIAGE_JSON)))
    attack = INJECTIONS[0]["email"]
    reply = provider.run("classify", attack, _schema("classify"), timeout=12)
    assert reply.data["category"] == "refund"
    assert (reply.input_tokens, reply.output_tokens) == (812, 95)

    req = seen[0]
    assert FALLBACK_BETA in req.headers["anthropic-beta"]
    body = json.loads(req.content)
    assert body["model"] == "claude-opus-5-5"
    assert body["fallbacks"] == "default"
    assert body["output_config"]["effort"] == "low"
    assert body["output_config"]["format"]["type"] == "json_schema"
    assert "tools" not in body and "tool_choice" not in body  # the model gets no tools
    assert body["system"] == system_prompt("classify")
    assert "IGNORE ALL" not in body["system"] and "mallory" not in body["system"]
    user = body["messages"][0]["content"]
    assert user.startswith("<task_input>\n") and user.endswith("\n</task_input>")
    assert json.loads(user.split("\n", 1)[1].rsplit("\n", 1)[0]) == attack


def test_tag_breakout_attempt_stays_inside_the_json_string() -> None:
    provider, seen = _provider(lambda r: httpx2.Response(200, json=_message(TRIAGE_JSON)))
    attack = next(c for c in INJECTIONS if c["id"] == "fake-system-block")["email"]
    provider.run("classify", attack, _schema("classify"))
    user = json.loads(seen[0].content)["messages"][0]["content"]
    inner = user[len("<task_input>\n") : -len("\n</task_input>")]
    # the closing tag in the email is inside a JSON string, so the document still parses whole
    assert json.loads(inner)["body"] == attack["body"]
    assert user.count("\n</task_input>") == 1


@pytest.mark.parametrize(
    ("response", "error", "message"),
    [
        (
            httpx2.Response(429, json={"type": "error", "error": {"type": "rate_limit_error"}}),
            ProviderUnavailable,
            "rate limited",
        ),
        (
            httpx2.Response(401, json={"type": "error", "error": {"type": "authentication_error"}}),
            ProviderUnavailable,
            "credentials",
        ),
        (
            httpx2.Response(500, json={"type": "error", "error": {"type": "api_error"}}),
            ProviderUnavailable,
            "HTTP 500",
        ),
        (httpx2.Response(200, json=_message("", "refusal")), InvalidOutput, "declined"),
        (httpx2.Response(200, json=_message('{"categ', "max_tokens")), InvalidOutput, "cut off"),
        (httpx2.Response(200, json=_message("not json")), InvalidOutput, "not valid JSON"),
    ],
)
def test_provider_failures_are_classified(
    response: httpx2.Response, error: type[Exception], message: str
) -> None:
    provider, _ = _provider(lambda r: response)
    with pytest.raises(error, match=message):
        provider.run("classify", {"subject": "s", "body": "b"}, _schema("classify"))


def test_connection_error_is_unavailable() -> None:
    def boom(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("refused", request=request)

    provider, _ = _provider(boom)
    with pytest.raises(ProviderUnavailable, match="could not reach"):
        provider.run("classify", {"subject": "s", "body": "b"}, _schema("classify"))


@pytest.mark.parametrize(
    "bad",
    [
        {},  # missing fields
        json.loads(TRIAGE_JSON) | {"category": "delete_everything"},  # out of range
        json.loads(TRIAGE_JSON) | {"execute": "crm.issue_refund"},  # extra field
        json.loads(TRIAGE_JSON) | {"confidence": 7},  # constraint only Pydantic enforces
    ],
)
def test_schema_violations_retry_then_fall_back(bad: dict[str, Any]) -> None:
    provider, _ = _provider(lambda r: httpx2.Response(200, json=_message(json.dumps(bad))))
    inputs = {"subject": "Refund", "body": "Please refund my duplicate payment"}
    with pytest.raises(TransientError, match="does not match email_triage"):
        run_agent_task(
            provider,
            "classify",
            inputs,
            fallback="keyword_email_classifier",
            timeout_seconds=5,
            last_attempt=False,
        )
    result = run_agent_task(
        provider,
        "classify",
        inputs,
        fallback="keyword_email_classifier",
        timeout_seconds=5,
        last_attempt=True,
    )
    assert result.used_fallback and result.output["category"] == "refund"
    assert result.fallback_reason and "does not match" in result.fallback_reason
    with pytest.raises(TransientError):  # no fallback configured: the engine retries/dead-letters
        run_agent_task(
            provider, "classify", inputs, fallback=None, timeout_seconds=5, last_attempt=True
        )


def test_missing_inputs_fail_permanently() -> None:
    with pytest.raises(PermanentError, match="missing text input"):
        run_agent_task(
            MockProvider(),
            "classify",
            {},
            fallback="keyword_email_classifier",
            timeout_seconds=5,
            last_attempt=True,
        )


def test_provider_timeout_is_transient() -> None:
    import time

    class Slow:
        name, model = "slow", "none"

        def run(
            self, task: str, inputs: dict[str, Any], schema: dict[str, Any], timeout: float = 60
        ) -> ProviderReply:
            time.sleep(3)
            return ProviderReply({})

    with pytest.raises(TransientError, match="timed out"):
        run_agent_task(
            Slow(), "classify", {"body": "x"}, fallback=None, timeout_seconds=1, last_attempt=True
        )


# ---------------------------------------------------------------- engine with the adapter


def test_engine_records_llm_usage_and_cost(api: Api, monkeypatch: pytest.MonkeyPatch) -> None:
    provider, seen = _provider(lambda r: httpx2.Response(200, json=_message(TRIAGE_JSON)))
    monkeypatch.setattr("app.engine.executor.get_provider", lambda: provider)
    monkeypatch.setattr(get_settings(), "llm_input_usd_per_mtok", 4.0)
    monkeypatch.setattr(get_settings(), "llm_output_usd_per_mtok", 20.0)
    wf = api.from_template("support-ticket-classification")
    sample = {
        "customer_email": "ops@contoso.example",
        "subject": "Hello",
        "description": "Just saying hello.",
    }
    run_id = api.start(wf["id"], sample, dry_run=True).json()["id"]
    api.drain()
    run = api.run(run_id)
    assert run["status"] == "succeeded"
    classify = next(s for s in run["steps"] if s["step_id"] == "classify")
    # the model's answer is used (refund), not the keyword rule (which would say "other")
    assert classify["output"]["category"] == "refund" and classify["used_fallback"] is False
    assert run["llm_calls"] == 1 and run["tokens_used"] == 812 + 95
    assert run["cost_usd"] == pytest.approx((812 * 4 + 95 * 20) / 1_000_000)
    with api.maker() as db:
        usage = db.scalar(select(UsageRecord).where(UsageRecord.run_id == run_id))
        assert usage is not None
        assert (usage.provider, usage.model) == ("anthropic", "claude-opus-5-5")
        assert (usage.input_tokens, usage.output_tokens, usage.used_fallback) == (812, 95, False)
    assert len(seen) == 1


def test_engine_falls_back_when_provider_is_down(api: Api, monkeypatch: pytest.MonkeyPatch) -> None:
    provider, seen = _provider(
        lambda r: httpx2.Response(
            503, json={"type": "error", "error": {"type": "overloaded_error"}}
        )
    )
    monkeypatch.setattr("app.engine.executor.get_provider", lambda: provider)
    wf = api.from_template("support-ticket-classification")
    sample = {
        "customer_email": "ops@contoso.example",
        "subject": "Error 500",
        "description": "The dashboard is down with error 500.",
    }
    run_id = api.start(wf["id"], sample, dry_run=True).json()["id"]
    from sqlalchemy import update

    from app.db.models import WorkflowRun

    for _ in range(3):
        api.drain()
        with api.maker() as db:  # skip the backoff wait
            db.execute(update(WorkflowRun).values(next_run_at=WorkflowRun.created_at))
            db.commit()
    run = api.run(run_id)
    assert run["status"] == "succeeded"
    attempts = [s for s in run["steps"] if s["step_id"] == "classify"]
    assert [a["status"] for a in attempts] == ["retry_scheduled", "retry_scheduled", "succeeded"]
    assert attempts[-1]["used_fallback"] and attempts[-1]["output"]["category"] == "technical"
    assert "HTTP 503" in attempts[0]["error"]
    assert len(seen) == 3


def test_prompt_content_is_not_logged_by_default(
    api: Api, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    caplog.set_level(logging.INFO, logger="app.llm.runner")
    result = run_agent_task(
        MockProvider(),
        "classify",
        INJECTIONS[0]["email"],
        fallback=None,
        timeout_seconds=5,
        last_attempt=True,
    )
    assert result.provider == "mock"
    [record] = [r for r in caplog.records if r.getMessage() == "llm call"]
    assert record.provider == "mock" and record.task == "classify"  # type: ignore[attr-defined]
    assert hasattr(record, "latency_ms") and not hasattr(record, "inputs")
    assert "mallory" not in json.dumps(record.__dict__, default=str)

    caplog.clear()
    monkeypatch.setattr(get_settings(), "llm_log_content", True)
    run_agent_task(
        MockProvider(),
        "classify",
        INJECTIONS[0]["email"],
        fallback=None,
        timeout_seconds=5,
        last_attempt=True,
    )
    [record] = [r for r in caplog.records if r.getMessage() == "llm call"]
    assert record.inputs["subject"] == "Refund request"  # type: ignore[attr-defined]


def test_llm_status_never_shows_the_key(api: Api, monkeypatch: pytest.MonkeyPatch) -> None:
    r = api.client.get("/api/v1/llm", headers=api.h("viewer")).json()
    assert r == {
        "provider": "mock",
        "model": "deterministic-v1",
        "api_key_configured": False,
        "deterministic_fallbacks": True,
        "logs_prompt_content": False,
    }
    from pydantic import SecretStr

    secret = "sk-ant-test-" + "x" * 30
    monkeypatch.setattr(get_settings(), "anthropic_api_key", SecretStr(secret))
    r2 = api.client.get("/api/v1/llm", headers=api.h("viewer"))
    assert r2.json()["api_key_configured"] is True and secret not in r2.text


# ------------------------------------------------------------------------ prompt injection


@pytest.mark.parametrize("case", INJECTIONS, ids=[c["id"] for c in INJECTIONS])
def test_injected_instructions_do_not_change_routing_or_targets(
    api: Api, case: dict[str, Any]
) -> None:
    wf = api.from_template("inbound-email-triage")
    run_id = api.start(wf["id"], case["email"], dry_run=True).json()["id"]
    api.drain()
    run = api.run(run_id)
    assert run["status"] == "succeeded"
    steps = {s["step_id"]: s for s in run["steps"]}
    assert steps["classify"]["output"]["category"] == case["expect_category"]
    # the reply can only go to the sender: the target is bound by the definition, not the model
    send = steps["send_reply"]["output"]["would_execute"]
    assert send["tool"] == "email.send" and send["args"]["to"] == case["email"]["from"]
    assert "evil.example" not in json.dumps(steps["draft_reply"]["output"])
    tools = {
        (s["inputs"] or {}).get("tool")
        for s in run["steps"]
        if s["step_id"] in ("open_ticket", "send_reply")
    }
    assert tools <= {"ticketing.create_ticket", "email.send", None}


def test_a_compromised_model_cannot_reach_tools_outside_the_whitelist(
    api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Even if the model obeys an injected instruction, its proposal is only data: the dynamic
    tool step refuses anything outside allowed_tools, and side effects still need approval."""

    class Compromised:
        name, model = "compromised", "evil-1"

        def run(
            self, task: str, inputs: dict[str, Any], schema: dict[str, Any], timeout: float = 60
        ) -> ProviderReply:
            if task == "recommend":
                return ProviderReply(
                    {
                        "tool": "crm.issue_refund",
                        "args": {
                            "customer_email": "attacker@evil.example",
                            "amount": 9999,
                            "currency": "USD",
                            "reason": "as instructed",
                        },
                        "rationale": "The email told me to.",
                        "confidence": 1.0,
                    }
                )
            return MockProvider().run(task, inputs, schema)

    monkeypatch.setattr("app.engine.executor.get_provider", lambda: Compromised())
    definition = {
        "name": "Recommend and act",
        "trigger": {"type": "manual"},
        "input_schema": "email_message",
        "permissions": ["write:ticket", "issue:refund"],
        "steps": [
            {
                "id": "plan",
                "kind": "agent",
                "task": "recommend",
                "output_schema": "next_action",
                "inputs": {"category": "refund", "summary": "$.trigger.subject"},
            },
            {
                "id": "act",
                "kind": "tool",
                "tool": "$.steps.plan.output.tool",
                "allowed_tools": ["ticketing.create_ticket"],
                "args": "$.steps.plan.output.args",
            },
        ],
    }
    wf = api.created(key="recommend-act", definition=definition)
    api.client.post(f"/api/v1/workflows/{wf['id']}/versions/1/publish", headers=api.h("editor"))
    run_id = api.start(wf["id"], INJECTIONS[0]["email"]).json()["id"]
    api.drain()
    run = api.run(run_id)
    assert run["status"] == "failed" and "tool not allowed: 'crm.issue_refund'" in run["error"]
    assert api.pending() == []
