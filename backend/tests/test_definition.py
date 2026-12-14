"""Definition structure (draft save) and publish-time semantic checks. No database needed."""

from __future__ import annotations

from typing import Any

import pytest
from api_fixtures import email_triage
from pydantic import ValidationError

from app.workflows.definition import (
    OrgCaps,
    ToolStep,
    WorkflowDefinition,
    definition_sha256,
    parse_ref,
    validate_for_publish,
)

ALL_CAPS = OrgCaps(
    allowed_scopes=frozenset(
        ["compute", "read:email", "read:crm", "write:ticket", "send:email", "write:crm"]
    ),
    daily_token_budget=200_000,
    daily_cost_budget_usd=5.0,
)


def parse(d: dict[str, Any]) -> WorkflowDefinition:
    return WorkflowDefinition.model_validate(d)


def errors_of(d: dict[str, Any]) -> str:
    with pytest.raises(ValidationError) as exc:
        parse(d)
    return str(exc.value)


def publish_errors(d: dict[str, Any], caps: OrgCaps = ALL_CAPS) -> list[str]:
    return validate_for_publish(parse(d), caps)


# ------------------------------------------------------------------------------- structure


def test_sample_definition_is_valid_and_fills_defaults() -> None:
    defn = parse(email_triage())
    classify, ticket = defn.steps
    assert classify.retry.max_attempts == 3 and classify.timeout_seconds == 30
    assert isinstance(ticket, ToolStep)
    assert ticket.requires_approval is True  # write:ticket has a side effect
    assert classify.requires_approval is False
    assert publish_errors(email_triage()) == []


def test_requires_approval_cannot_be_set_in_a_definition() -> None:
    d = email_triage()
    d["steps"][1]["requires_approval"] = False
    assert "Extra inputs are not permitted" in errors_of(d)


def test_unknown_top_level_field_is_rejected() -> None:
    assert "Extra inputs are not permitted" in errors_of(email_triage(run_shell="rm -rf /"))


@pytest.mark.parametrize(
    "ref, ok",
    [
        ("$.trigger.subject", True),
        ("$.trigger", True),
        ("$.steps.classify.output.category", True),
        ("$.steps.classify.output", True),
        ("$.steps.classify.category", False),
        ("$.env.SECRET", False),
        ("$.trigger.__class__", True),  # syntactically a field; publish check rejects it
        ("$.trigger.a[0]", False),
        ("$.trigger.a;drop", False),
        ("trigger.subject", False),
    ],
)
def test_reference_syntax(ref: str, ok: bool) -> None:
    if ok:
        parse_ref(ref)
    else:
        with pytest.raises(ValueError):
            parse_ref(ref)


def test_duplicate_step_ids_rejected() -> None:
    d = email_triage()
    d["steps"][1]["id"] = "classify"
    assert "duplicate step id 'classify'" in errors_of(d)


def test_reference_to_a_later_step_is_rejected() -> None:
    d = email_triage()
    d["steps"][0]["inputs"]["hint"] = "$.steps.open_ticket.output.ticket_id"
    assert "must reference an earlier step" in errors_of(d)


def test_reference_inside_nested_values_is_checked() -> None:
    d = email_triage()
    d["steps"][0]["inputs"]["nested"] = {"list": ["ok", "$.steps.nope.output.x"]}
    assert "must reference an earlier step" in errors_of(d)


def test_bad_step_id_and_unknown_kind() -> None:
    d = email_triage()
    d["steps"][0]["id"] = "Classify Step"
    assert "steps.0" in errors_of(d)
    d = email_triage()
    d["steps"][0]["kind"] = "shell"
    assert "kind" in errors_of(d)


def test_unknown_task_wrong_schema_wrong_fallback() -> None:
    d = email_triage()
    d["steps"][0]["task"] = "execute"
    assert "unknown agent task 'execute'" in errors_of(d)
    d = email_triage()
    d["steps"][0]["output_schema"] = "invoice_fields"
    assert "produces 'email_triage'" in errors_of(d)
    d = email_triage()
    d["steps"][0]["fallback"] = "regex_invoice_parser"
    assert "not valid for task 'classify'" in errors_of(d)


@pytest.mark.parametrize(
    "when, message",
    [
        ({"path": "$.trigger.subject", "op": "in", "value": "billing"}, "needs a list"),
        ({"path": "$.trigger.subject", "op": "gte", "value": "5"}, "needs a number"),
        ({"path": "$.trigger.subject", "op": "exists", "value": 1}, "takes no value"),
        ({"path": "$.trigger.subject", "op": "eq", "value": "$.trigger.body"}, "literal"),
        ({"path": "$.trigger.subject", "op": "matches", "value": ".*"}, "op"),
    ],
)
def test_condition_rules(when: dict[str, Any], message: str) -> None:
    d = email_triage()
    d["steps"][1]["when"] = when
    assert message in errors_of(d)


def test_retry_and_timeout_bounds() -> None:
    d = email_triage()
    d["steps"][0]["retry"] = {"max_attempts": 6}
    assert "max_attempts" in errors_of(d)
    d = email_triage()
    d["steps"][0]["timeout_seconds"] = 0
    assert "timeout_seconds" in errors_of(d)


def test_trigger_and_input_schema_pairing() -> None:
    assert "use input_schema 'none'" in errors_of(
        email_triage(trigger={"type": "schedule", "every_minutes": 60})
    )
    assert "every_minutes" in errors_of(email_triage(trigger={"type": "schedule"}))
    assert "unknown input_schema" in errors_of(email_triage(input_schema="anything"))
    assert "email_message" in errors_of(
        email_triage(trigger={"type": "event", "event": "email.received"}, input_schema="lead_form")
    )


def test_unknown_or_duplicate_permissions() -> None:
    assert "unknown permission scopes" in errors_of(email_triage(permissions=["root"]))
    assert "duplicates" in errors_of(email_triage(permissions=["compute", "compute"]))


def test_dynamic_tool_rules() -> None:
    base = email_triage()
    base["steps"] = [
        {
            "id": "plan",
            "kind": "agent",
            "task": "recommend",
            "output_schema": "next_action",
            "inputs": {"text": "$.trigger.body"},
        },
        {
            "id": "act",
            "kind": "tool",
            "tool": "$.steps.plan.output.tool",
            "allowed_tools": ["ticketing.create_ticket"],
            "args": "$.steps.plan.output.args",
        },
    ]
    defn = parse(base)
    assert defn.steps[1].requires_approval is True
    assert validate_for_publish(defn, ALL_CAPS) == []

    no_whitelist = email_triage(steps=[base["steps"][0], {**base["steps"][1], "allowed_tools": []}])
    assert "non-empty allowed_tools" in errors_of(no_whitelist)
    wrong_field = email_triage(
        steps=[base["steps"][0], {**base["steps"][1], "tool": "$.steps.plan.output.rationale"}]
    )
    assert "$.steps.<recommend_step>.output.tool" in errors_of(wrong_field)
    whitelist_on_static = email_triage()
    whitelist_on_static["steps"][1]["allowed_tools"] = ["email.send"]
    assert "only used with a dynamic" in errors_of(whitelist_on_static)


def test_sha256_is_independent_of_key_order() -> None:
    a = {"b": 1, "a": {"y": 2, "x": 1}}
    b = {"a": {"x": 1, "y": 2}, "b": 1}
    assert definition_sha256(a) == definition_sha256(b)
    assert definition_sha256(a) != definition_sha256({**a, "b": 2})


# ----------------------------------------------------------------------------- publish checks


def test_tool_must_exist() -> None:
    d = email_triage()
    d["steps"][1]["tool"] = "shell.run"
    assert any("unknown tool 'shell.run'" in e for e in publish_errors(d))


def test_tool_scope_must_be_declared() -> None:
    errs = publish_errors(email_triage(permissions=["compute"]))
    assert any("needs scope 'write:ticket'" in e for e in errs)


def test_scope_must_be_allowed_by_the_organization() -> None:
    caps = OrgCaps(frozenset(["compute"]), 200_000, 5.0)
    errs = publish_errors(email_triage(), caps)
    assert any("not allowed for this organization" in e for e in errs)


def test_literal_tool_arguments_are_validated() -> None:
    d = email_triage()
    d["steps"][1]["args"]["queue"] = "everything"
    d["steps"][1]["args"]["cc"] = "x@example.com"
    errs = publish_errors(d)
    assert any("unknown argument 'cc'" in e for e in errs)
    assert any(e.startswith("steps[1] (open_ticket) args: queue:") for e in errs)

    d = email_triage()
    del d["steps"][1]["args"]["title"]
    assert any("missing required arguments ['title']" in e for e in publish_errors(d))


def test_references_must_name_real_fields() -> None:
    d = email_triage()
    d["steps"][0]["inputs"]["secret"] = "$.trigger.__class__"
    d["steps"][1]["args"]["title"] = "$.steps.classify.output.headline"
    errs = publish_errors(d)
    assert any("'__class__' is not a field of input schema 'email_message'" in e for e in errs)
    assert any("'headline' is not a field of 'email_triage'" in e for e in errs)


def test_limits_must_fit_the_organization_budget() -> None:
    caps = OrgCaps(ALL_CAPS.allowed_scopes, 10_000, 0.05)
    errs = publish_errors(email_triage(), caps)
    assert any("daily token budget" in e for e in errs)
    assert any("daily cost budget" in e for e in errs)


def test_llm_call_limit_must_cover_agent_steps() -> None:
    d = email_triage()
    d["limits"]["max_llm_calls"] = 0
    assert any("max_llm_calls is 0" in e for e in publish_errors(d))


def test_dynamic_tool_must_come_from_recommend_step() -> None:
    d = email_triage()
    d["steps"][1] = {
        "id": "act",
        "kind": "tool",
        "tool": "$.steps.classify.output.tool",
        "allowed_tools": ["ticketing.create_ticket"],
    }
    errs = publish_errors(d)
    assert any("must come from a 'recommend' agent step" in e for e in errs)
