"""Engine behaviour: approvals, dry run, retries, dead letter, idempotency, cancellation,
kill switch, replay, permissions at run time, limits and triggers."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from api_fixtures import Api
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.connectors import mock
from app.core.config import get_settings
from app.db.models import (
    Approval,
    AuditEvent,
    ConnectorAction,
    IntegrationAccount,
    MockOutboxEmail,
    MockTicket,
    Organization,
    StepRun,
    WorkflowRun,
)
from app.engine.errors import PermanentError, TransientError
from app.engine.queue import claim_next
from app.engine.scheduler import enqueue_due_schedules
from app.engine.states import TRANSITIONS, can_transition
from app.workflows.library import load_templates

TRIAGE = load_templates()["inbound-email-triage"]["sample_input"]
INVOICE = load_templates()["invoice-extraction"]["sample_input"]


def count(api: Api, model: Any, **where: Any) -> int:
    with api.maker() as db:
        q = select(func.count()).select_from(model)
        for k, v in where.items():
            q = q.where(getattr(model, k) == v)
        return int(db.scalar(q) or 0)


def step_statuses(run: dict[str, Any]) -> dict[str, str]:
    return {s["step_id"]: s["status"] for s in run["steps"]}


@pytest.fixture
def triage(api: Api) -> dict[str, Any]:
    return api.from_template("inbound-email-triage")


@pytest.fixture
def flaky(monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, int]]:
    """Make ticketing.create_ticket fail with a transient error `failures` times."""
    state = {"failures": 0, "calls": 0}
    real = mock.HANDLERS["ticketing.create_ticket"]

    def handler(ctx: mock.Ctx, args: dict[str, Any]) -> dict[str, Any]:
        state["calls"] += 1
        if state["calls"] <= state["failures"]:
            raise TransientError("helpdesk API returned 503")
        return real(ctx, args)

    monkeypatch.setitem(mock.HANDLERS, "ticketing.create_ticket", handler)
    yield state


def no_backoff(api: Api) -> None:
    """Make every scheduled retry due now, so drain() picks it up."""
    with api.maker() as db:
        db.execute(update(WorkflowRun).values(next_run_at=datetime.now(UTC) - timedelta(seconds=1)))
        db.commit()


# ------------------------------------------------------------------------- state machine


def test_state_machine_table() -> None:
    assert can_transition("queued", "running") and can_transition("running", "waiting_approval")
    assert can_transition("waiting_approval", "queued")
    assert not can_transition("succeeded", "queued")
    assert not can_transition("queued", "succeeded")
    assert not can_transition("waiting_approval", "running")
    for terminal in ("succeeded", "failed", "dead_letter", "cancelled", "rejected"):
        assert TRANSITIONS[terminal] == frozenset()


# ------------------------------------------------------------------ approvals and sandbox


def test_sandbox_run_waits_for_each_approval_then_acts_once(
    api: Api, triage: dict[str, Any]
) -> None:
    r = api.start(triage["id"], TRIAGE)
    assert r.status_code == 201 and r.json()["status"] == "queued"
    run_id = r.json()["id"]
    api.drain()

    run = api.run(run_id)
    assert run["status"] == "waiting_approval"
    assert step_statuses(run) == {"classify": "succeeded", "open_ticket": "waiting_approval"}
    [approval] = api.pending()
    assert approval["tool_name"] == "ticketing.create_ticket" and approval["target"] == "billing"
    assert approval["payload"]["customer_email"] == "dana.lee@example.com"
    assert approval["evidence"]["agent_outputs"]["classify"]["output"]["category"] == "billing"
    assert count(api, MockTicket, run_id=run_id) == 0  # nothing happened before approval

    assert api.decide(approval["id"]).status_code == 200
    api.drain()
    run = api.run(run_id)
    assert run["status"] == "waiting_approval"
    [email_approval] = api.pending()
    assert email_approval["tool_name"] == "email.send"
    assert email_approval["target"] == "dana.lee@example.com"
    assert count(api, MockTicket, run_id=run_id) == 1

    api.decide(email_approval["id"])
    api.drain()
    run = api.run(run_id)
    assert run["status"] == "succeeded" and run["finished_at"]
    assert set(step_statuses(run).values()) == {"succeeded"}
    assert count(api, MockTicket, run_id=run_id) == 1
    assert count(api, MockOutboxEmail, run_id=run_id) == 1
    assert count(api, ConnectorAction) == 2
    # the executed payload is the approved one
    with api.maker() as db:
        action = db.scalar(
            select(ConnectorAction).where(
                ConnectorAction.idempotency_key == f"run:{run_id}:step:send_reply"
            )
        )
        assert action is not None and action.request == email_approval["payload"]


def test_rejection_stops_the_run_without_side_effects(api: Api, triage: dict[str, Any]) -> None:
    run_id = api.start(triage["id"], TRIAGE).json()["id"]
    api.drain()
    [approval] = api.pending()
    r = api.decide(approval["id"], approve=False)
    assert r.status_code == 200 and r.json()["status"] == "rejected"
    api.drain()
    run = api.run(run_id)
    assert run["status"] == "rejected" and "wrong customer" in run["error"]
    assert step_statuses(run)["open_ticket"] == "rejected"
    assert "draft_reply" not in step_statuses(run)
    assert count(api, MockTicket, run_id=run_id) == 0
    assert api.decide(approval["id"]).status_code == 409  # already decided


def test_reject_needs_a_reason(api: Api, triage: dict[str, Any]) -> None:
    api.start(triage["id"], TRIAGE)
    api.drain()
    [approval] = api.pending()
    r = api.client.post(
        f"/api/v1/approvals/{approval['id']}/reject", headers=api.h("approver"), json={}
    )
    assert r.status_code == 422


def test_only_approvers_and_admins_decide(api: Api, triage: dict[str, Any]) -> None:
    api.start(triage["id"], TRIAGE, who="admin")
    api.drain()
    [approval] = api.pending()
    for who in ("viewer", "editor"):
        assert api.decide(approval["id"], who=who).status_code == 403
    assert api.decide(approval["id"], who="admin").status_code == 200  # admin may self-approve


def test_no_self_approval(
    api: Api, triage: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    # give the approver the right to start runs too, then let them try to approve their own
    with api.maker() as db:
        from app.db.models import Membership, User

        uid = db.scalar(select(User.id).where(User.email == "approver@demo.local"))
        m = db.scalar(select(Membership).where(Membership.user_id == uid))
        assert m is not None
        m.role = "admin"
        db.commit()
    api.start(triage["id"], TRIAGE, who="approver")
    api.drain()
    [approval] = api.pending()
    with api.maker() as db:
        m = db.scalar(select(Membership).where(Membership.user_id == uid))
        assert m is not None
        m.role = "approver"
        db.commit()
    r = api.decide(approval["id"], who="approver")
    assert r.status_code == 403 and "you started" in r.json()["detail"]
    monkeypatch.setattr(get_settings(), "allow_self_approval", True)
    assert api.decide(approval["id"], who="approver").status_code == 200


def test_tampered_approval_payload_is_refused(api: Api, triage: dict[str, Any]) -> None:
    run_id = api.start(triage["id"], TRIAGE).json()["id"]
    api.drain()
    [approval] = api.pending()
    api.decide(approval["id"])
    with api.maker() as db:
        a = db.get(Approval, approval["id"])
        assert a is not None
        a.payload = {**a.payload, "customer_email": "attacker@example.net"}
        db.commit()
    api.drain()
    run = api.run(run_id)
    assert run["status"] == "failed" and "modified after approval" in run["error"]
    assert count(api, MockTicket, run_id=run_id) == 0


def test_dry_run_records_actions_without_approval(api: Api, triage: dict[str, Any]) -> None:
    run_id = api.start(triage["id"], TRIAGE, dry_run=True).json()["id"]
    api.drain()
    run = api.run(run_id)
    assert run["status"] == "succeeded" and run["mode"] == "dry_run"
    ticket = next(s for s in run["steps"] if s["step_id"] == "open_ticket")
    assert ticket["output"]["dry_run"] is True and ticket["output"]["ticket_id"] is None
    assert ticket["output"]["would_execute"]["tool"] == "ticketing.create_ticket"
    assert api.pending() == []
    assert count(api, MockTicket, run_id=run_id) == 0 and count(api, ConnectorAction) == 0


def test_integration_in_dry_run_mode_overrides_a_sandbox_run(
    api: Api, triage: dict[str, Any]
) -> None:
    with api.maker() as db:
        db.execute(update(IntegrationAccount).values(mode="dry_run"))
        db.commit()
    run_id = api.start(triage["id"], TRIAGE).json()["id"]
    api.drain()
    assert api.run(run_id)["status"] == "succeeded"
    assert api.pending() == [] and count(api, ConnectorAction) == 0


def test_spam_skips_guarded_steps(api: Api, triage: dict[str, Any]) -> None:
    spam = {
        "from": "promo@example.net",
        "subject": "You have won a prize",
        "body": "Click here to claim your crypto giveaway prize, winner!",
    }
    run_id = api.start(triage["id"], spam).json()["id"]
    api.drain()
    run = api.run(run_id)
    assert run["status"] == "succeeded"
    assert step_statuses(run) == {
        "classify": "succeeded",
        "open_ticket": "skipped",
        "draft_reply": "skipped",
        "send_reply": "skipped",
    }


# -------------------------------------------------------------------- retries and errors


def test_transient_errors_are_retried_with_backoff(
    api: Api, triage: dict[str, Any], flaky: dict[str, int]
) -> None:
    flaky["failures"] = 2
    run_id = api.start(triage["id"], TRIAGE).json()["id"]
    api.drain()
    [approval] = api.pending()
    api.decide(approval["id"])
    api.drain()  # attempt fails, run is re-queued with backoff (2 s)
    with api.maker() as db:
        run = db.get(WorkflowRun, run_id)
        assert run is not None and run.status == "queued"
        assert run.next_run_at > datetime.now(UTC)
        assert "503" in (run.error or "")
    no_backoff(api)
    api.drain()
    no_backoff(api)
    api.drain()
    run_out = api.run(run_id)
    assert run_out["status"] == "waiting_approval"  # ticket done, now waiting for the email
    assert flaky["calls"] == 3
    assert count(api, MockTicket, run_id=run_id) == 1
    assert count(api, ConnectorAction) == 1


def test_retries_exhausted_go_to_dead_letter(api: Api, flaky: dict[str, int]) -> None:
    flaky["failures"] = 99
    wf = api.from_template("invoice-extraction")
    run_id = api.start(wf["id"], INVOICE).json()["id"]
    api.drain()
    # store_document waits for approval first (sandbox files)
    [approval] = api.pending()
    api.decide(approval["id"])
    api.drain()
    [ticket_approval] = api.pending()
    api.decide(ticket_approval["id"])
    for _ in range(4):
        api.drain()
        no_backoff(api)
    run = api.run(run_id)
    assert run["status"] == "dead_letter" and run["error_step_id"] == "flag_large"
    attempts = [s for s in run["steps"] if s["step_id"] == "flag_large"]
    assert [a["status"] for a in attempts] == ["retry_scheduled", "retry_scheduled", "dead_letter"]
    assert flaky["calls"] == 3  # default max_attempts, then no more calls
    assert count(api, MockTicket, run_id=run_id) == 0
    assert len(api.pending()) == 0  # one approval covered all attempts


def test_agent_step_retries_then_dead_letters(api: Api, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.llm import runner
    from app.llm.runner import ProviderReply, ProviderUnavailable

    class Down:
        name, model = "down", "none"

        def run(
            self, task: str, inputs: dict[str, Any], schema: dict[str, Any], timeout: float = 60
        ) -> ProviderReply:
            raise ProviderUnavailable("connection refused")

    monkeypatch.setattr(runner, "get_provider", lambda: Down())
    monkeypatch.setattr("app.engine.executor.get_provider", lambda: Down())
    d = api.from_template("support-ticket-classification", publish=False)
    # remove the fallback so the provider outage is visible
    v = api.client.get(f"/api/v1/workflows/{d['id']}/versions/1", headers=api.h("editor")).json()
    definition = v["definition"]
    del definition["steps"][0]["fallback"]
    definition["steps"][0]["retry"] = {"max_attempts": 2, "backoff_seconds": 0}
    api.client.put(
        f"/api/v1/workflows/{d['id']}/versions/1",
        headers=api.h("editor"),
        json={"definition": definition},
    )
    api.client.post(f"/api/v1/workflows/{d['id']}/versions/1/publish", headers=api.h("editor"))
    sample = load_templates()["support-ticket-classification"]["sample_input"]
    run_id = api.start(d["id"], sample).json()["id"]
    api.drain()
    run = api.run(run_id)
    assert run["status"] == "dead_letter" and run["error_step_id"] == "classify"
    attempts = [s for s in run["steps"] if s["step_id"] == "classify"]
    assert [a["status"] for a in attempts] == ["retry_scheduled", "dead_letter"]
    assert all(a["error_kind"] == "transient" for a in attempts)


def test_fallback_used_on_last_attempt(api: Api, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.llm.runner import ProviderReply

    class Garbage:
        name, model = "garbage", "none"

        def run(
            self, task: str, inputs: dict[str, Any], schema: dict[str, Any], timeout: float = 60
        ) -> ProviderReply:
            return ProviderReply({"category": "everything", "priority": "now"})

    monkeypatch.setattr("app.engine.executor.get_provider", lambda: Garbage())
    wf = api.from_template("support-ticket-classification")
    sample = load_templates()["support-ticket-classification"]["sample_input"]
    run_id = api.start(wf["id"], sample, dry_run=True).json()["id"]
    for _ in range(3):
        api.drain()
        no_backoff(api)
    run = api.run(run_id)
    assert run["status"] == "succeeded"
    attempts = [s for s in run["steps"] if s["step_id"] == "classify"]
    assert [a["status"] for a in attempts] == ["retry_scheduled", "retry_scheduled", "succeeded"]
    assert attempts[-1]["used_fallback"] is True
    assert attempts[-1]["output"]["category"] == "technical"
    assert "does not match" in attempts[-1]["error"]


def test_invalid_tool_arguments_fail_permanently(api: Api) -> None:
    wf = api.from_template("support-ticket-classification")
    sample = dict(load_templates()["support-ticket-classification"]["sample_input"])
    sample["customer_email"] = "nobody@unknown.example"
    sample["subject"] = "x" * 250  # summary becomes too long for nothing, still valid
    run_id = api.start(wf["id"], sample, dry_run=True).json()["id"]
    api.drain()
    assert api.run(run_id)["status"] == "succeeded"

    # now break the arguments at run time: a reference that resolves to an invalid value
    v = api.client.get(f"/api/v1/workflows/{wf['id']}/versions/1", headers=api.h("editor")).json()
    definition = v["definition"]
    definition["steps"][2]["args"]["priority"] = "$.steps.classify.output.sentiment"
    api.client.post(
        f"/api/v1/workflows/{wf['id']}/versions",
        headers=api.h("editor"),
        json={"definition": definition},
    )
    api.client.post(f"/api/v1/workflows/{wf['id']}/versions/2/publish", headers=api.h("editor"))
    run_id = api.start(wf["id"], sample, dry_run=True).json()["id"]
    api.drain()
    run = api.run(run_id)
    assert run["status"] == "failed" and run["error_step_id"] == "open_ticket"
    assert "invalid arguments for ticketing.create_ticket: priority" in run["error"]
    failed = [s for s in run["steps"] if s["step_id"] == "open_ticket"]
    assert len(failed) == 1 and failed[0]["error_kind"] == "permanent"  # not retried


def test_scope_revoked_after_publish_is_enforced_at_run_time(
    api: Api, triage: dict[str, Any]
) -> None:
    with api.maker() as db:
        org = db.get(Organization, api.orgs["northwind"])
        assert org is not None
        org.allowed_scopes = [s for s in org.allowed_scopes if s != "write:ticket"]
        db.commit()
    run_id = api.start(triage["id"], TRIAGE).json()["id"]
    api.drain()
    run = api.run(run_id)
    assert run["status"] == "failed" and "write:ticket is not allowed" in run["error"]


def test_dynamic_tool_outside_whitelist_is_refused(api: Api) -> None:
    definition = {
        "name": "Recommend and act",
        "trigger": {"type": "manual"},
        "input_schema": "email_message",
        "permissions": ["write:ticket", "send:email"],
        "steps": [
            {
                "id": "classify",
                "kind": "agent",
                "task": "classify",
                "output_schema": "email_triage",
                "inputs": {"subject": "$.trigger.subject", "body": "$.trigger.body"},
            },
            {
                "id": "plan",
                "kind": "agent",
                "task": "recommend",
                "output_schema": "next_action",
                "inputs": {
                    "category": "$.steps.classify.output.category",
                    "summary": "$.steps.classify.output.summary",
                    "priority": "$.steps.classify.output.priority",
                },
            },
            {
                "id": "act",
                "kind": "tool",
                "tool": "$.steps.plan.output.tool",
                "allowed_tools": ["email.send"],
                "args": "$.steps.plan.output.args",
            },
        ],
    }
    wf = api.created(key="recommend-act", definition=definition)
    api.client.post(f"/api/v1/workflows/{wf['id']}/versions/1/publish", headers=api.h("editor"))
    run_id = api.start(wf["id"], TRIAGE).json()["id"]
    api.drain()
    run = api.run(run_id)
    # the rule recommends ticketing.create_ticket, which this step did not whitelist
    assert run["status"] == "failed" and "tool not allowed" in run["error"]
    assert api.pending() == []

    hello = {"from": "fan@example.org", "subject": "Thanks", "body": "Thanks, great product!"}
    run_id = api.start(wf["id"], hello).json()["id"]
    api.drain()
    run = api.run(run_id)
    assert run["status"] == "succeeded" and step_statuses(run)["act"] == "skipped"


# --------------------------------------------------------------------------- idempotency


def test_idempotency_key_returns_the_same_run(api: Api, triage: dict[str, Any]) -> None:
    first = api.start(triage["id"], TRIAGE, key="mail-123")
    second = api.start(triage["id"], TRIAGE, key="mail-123")
    assert first.status_code == 201 and second.status_code == 200
    assert first.json()["id"] == second.json()["id"]
    assert count(api, WorkflowRun) == 1


def test_connector_actions_are_exactly_once(api: Api) -> None:
    payload = {"title": "Duplicate test", "priority": "normal", "queue": "general"}
    with api.maker() as db:
        org = api.orgs["northwind"]
        a = mock.execute_side_effect(db, org, None, "ticketing.create_ticket", payload, "k-1")
        db.commit()
        b = mock.execute_side_effect(db, org, None, "ticketing.create_ticket", payload, "k-1")
        db.commit()
        assert a["ticket_id"] == b["ticket_id"] and b["deduplicated"] is True
        with pytest.raises(PermanentError):
            mock.execute_side_effect(
                db,
                org,
                None,
                "email.send",
                {"to": "x@example.com", "subject": "s", "body": "b"},
                "k-1",
            )
    assert count(api, MockTicket, title="Duplicate test") == 1


def test_lease_expiry_resumes_without_repeating_completed_steps(
    api: Api, triage: dict[str, Any]
) -> None:
    run_id = api.start(triage["id"], TRIAGE).json()["id"]
    api.drain()
    [approval] = api.pending()
    api.decide(approval["id"])
    api.drain()
    [email] = api.pending()
    api.decide(email["id"])
    # simulate a worker that claimed the run and died mid-step
    with api.maker() as db:
        assert claim_next(db) == run_id
        db.add(
            StepRun(run_id=run_id, step_id="crash_marker", position=99, attempt=1, status="running")
        )
        db.execute(
            update(WorkflowRun)
            .where(WorkflowRun.id == run_id)
            .values(lease_until=datetime.now(UTC) - timedelta(seconds=1))
        )
        db.commit()
    api.drain()  # another worker reclaims the expired lease
    run = api.run(run_id)
    assert run["status"] == "succeeded"
    assert count(api, MockTicket, run_id=run_id) == 1
    assert count(api, MockOutboxEmail, run_id=run_id) == 1
    classify_attempts = [s for s in run["steps"] if s["step_id"] == "classify"]
    assert len(classify_attempts) == 1  # never executed twice


# ----------------------------------------------------------------- cancel, kill switch


def test_cancel_queued_and_waiting_runs(api: Api, triage: dict[str, Any]) -> None:
    queued = api.start(triage["id"], TRIAGE).json()["id"]
    r = api.client.post(f"/api/v1/runs/{queued}/cancel", headers=api.h("editor"))
    assert r.status_code == 200 and r.json()["status"] == "cancelled"
    api.drain()
    assert api.run(queued)["steps"] == []  # never started

    waiting = api.start(triage["id"], TRIAGE).json()["id"]
    api.drain()
    [approval] = api.pending()
    api.client.post(f"/api/v1/runs/{waiting}/cancel", headers=api.h("editor"))
    run = api.run(waiting)
    assert run["status"] == "cancelled" and run["approvals"][0]["status"] == "cancelled"
    assert api.decide(approval["id"]).status_code == 409
    assert (
        api.client.post(f"/api/v1/runs/{waiting}/cancel", headers=api.h("editor")).status_code
        == 409
    )
    assert (
        api.client.post(f"/api/v1/runs/{waiting}/cancel", headers=api.h("viewer")).status_code
        == 403
    )


def test_global_kill_switch(
    api: Api, triage: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    run_id = api.start(triage["id"], TRIAGE).json()["id"]
    monkeypatch.setattr(get_settings(), "execution_paused", True)
    assert api.drain() == 0
    assert api.run(run_id)["status"] == "queued"
    assert api.client.get("/api/v1/org", headers=api.h("viewer")).json()[
        "execution_paused_globally"
    ]
    monkeypatch.setattr(get_settings(), "execution_paused", False)
    api.drain()
    assert api.run(run_id)["status"] == "waiting_approval"


def test_org_pause_is_admin_only_and_stops_claims(api: Api, triage: dict[str, Any]) -> None:
    assert api.client.post("/api/v1/org/pause", headers=api.h("editor")).status_code == 403
    assert api.client.post("/api/v1/org/pause", headers=api.h("admin")).json()["paused"] is True
    run_id = api.start(triage["id"], TRIAGE).json()["id"]
    assert api.drain() == 0 and api.run(run_id)["status"] == "queued"
    api.client.post("/api/v1/org/resume", headers=api.h("admin"))
    api.drain()
    assert api.run(run_id)["status"] == "waiting_approval"


def test_concurrency_cap(api: Api, triage: dict[str, Any]) -> None:
    with api.maker() as db:
        org = db.get(Organization, api.orgs["northwind"])
        assert org is not None
        org.max_concurrent_runs = 1
        db.commit()
    a = api.start(triage["id"], TRIAGE).json()["id"]
    b = api.start(triage["id"], TRIAGE).json()["id"]
    with api.maker() as db:
        assert claim_next(db) == a
        assert claim_next(db) is None  # a is still running (lease held)
    with api.maker() as db:
        db.execute(update(WorkflowRun).where(WorkflowRun.id == a).values(status="succeeded"))
        db.commit()
        assert claim_next(db) == b


def test_paused_workflow_rejects_new_runs(api: Api, triage: dict[str, Any]) -> None:
    api.client.post(f"/api/v1/workflows/{triage['id']}/pause", headers=api.h("editor"))
    r = api.start(triage["id"], TRIAGE)
    assert r.status_code == 409 and "paused" in r.json()["detail"]


def test_unpublished_workflow_and_bad_input(api: Api) -> None:
    draft = api.from_template("invoice-extraction", publish=False)
    assert api.start(draft["id"], INVOICE).status_code == 409
    wf = api.from_template("invoice-extraction", key="inv2")
    r = api.start(wf["id"], {"document_name": "x.txt"})
    assert r.status_code == 422
    assert any("content" in e for e in r.json()["detail"]["errors"])
    r = api.start(wf["id"], {**INVOICE, "run_shell": "rm -rf /"})
    assert r.status_code == 422


def test_viewer_and_approver_cannot_start_runs(api: Api, triage: dict[str, Any]) -> None:
    for who in ("viewer", "approver"):
        assert api.start(triage["id"], TRIAGE, who=who).status_code == 403


def test_run_time_limit(api: Api, triage: dict[str, Any]) -> None:
    run_id = api.start(triage["id"], TRIAGE).json()["id"]
    with api.maker() as db:
        db.execute(
            update(WorkflowRun)
            .where(WorkflowRun.id == run_id)
            .values(started_at=datetime.now(UTC) - timedelta(hours=1))
        )
        db.commit()
    api.drain()
    run = api.run(run_id)
    assert run["status"] == "failed" and "max_run_seconds" in run["error"]


# --------------------------------------------------------------------------------- replay


def test_replay_after_dead_letter_reuses_verified_outputs(api: Api, flaky: dict[str, int]) -> None:
    flaky["failures"] = 99
    wf = api.from_template("support-ticket-classification")
    sample = load_templates()["support-ticket-classification"]["sample_input"]
    run_id = api.start(wf["id"], sample).json()["id"]
    api.drain()
    [approval] = api.pending()
    api.decide(approval["id"])
    for _ in range(4):
        api.drain()
        no_backoff(api)
    assert api.run(run_id)["status"] == "dead_letter"
    flaky["failures"] = 0
    r = api.client.post(f"/api/v1/runs/{run_id}/replay", headers=api.h("editor"), json={})
    assert r.status_code == 201, r.text
    replay = r.json()
    assert replay["replay_of_run_id"] == run_id and replay["replay_from_step"] == "open_ticket"
    copied = {s["step_id"]: s for s in replay["steps"]}
    assert set(copied) == {"classify", "lookup"}
    assert copied["classify"]["error"] == f"copied from run {run_id}"
    api.drain()
    [new_approval] = api.pending()
    assert new_approval["run_id"] == replay["id"]
    api.decide(new_approval["id"])
    api.drain()
    assert api.run(replay["id"])["status"] == "succeeded"
    assert count(api, MockTicket, run_id=replay["id"]) == 1


def test_replay_never_repeats_a_side_effect(api: Api, triage: dict[str, Any]) -> None:
    run_id = api.start(triage["id"], TRIAGE).json()["id"]
    api.drain()
    api.decide(api.pending()[0]["id"])
    api.drain()
    api.decide(api.pending()[0]["id"])
    api.drain()
    assert api.run(run_id)["status"] == "succeeded"
    r = api.client.post(
        f"/api/v1/runs/{run_id}/replay", headers=api.h("editor"), json={"from_step": "classify"}
    )
    assert r.status_code == 409 and "already performed a side effect" in r.json()["detail"]
    r = api.client.post(f"/api/v1/runs/{run_id}/replay", headers=api.h("editor"), json={})
    assert r.status_code == 409  # every step succeeded
    queued = api.start(triage["id"], TRIAGE).json()["id"]
    r = api.client.post(f"/api/v1/runs/{queued}/replay", headers=api.h("editor"), json={})
    assert r.status_code == 409  # not finished


# ------------------------------------------------------------------------------- triggers


def test_inbound_email_starts_event_workflows(api: Api, triage: dict[str, Any]) -> None:
    api.from_template("invoice-extraction")  # manual trigger: not started by email
    r = api.client.post(
        "/api/v1/sandbox/inbox",
        headers=api.h("editor"),
        json={
            "from": "dana.lee@example.com",
            "subject": "Refund please",
            "body": "Please refund my last payment.",
        },
    )
    assert r.status_code == 201
    [run_id] = r.json()["run_ids"]
    run = api.run(run_id)
    assert run["trigger_type"] == "event" and run["input"]["message_id"] == r.json()["message_id"]
    assert run["idempotency_key"] == f"email:{r.json()['message_id']}"


def test_schedule_enqueues_once_per_period(api: Api) -> None:
    wf = api.from_template("weekly-report")
    now = datetime(2026, 12, 14, 9, 0, tzinfo=UTC)
    with api.maker() as db:
        assert enqueue_due_schedules(db, now) == 1
        assert enqueue_due_schedules(db, now + timedelta(hours=1)) == 0  # same week bucket
        assert enqueue_due_schedules(db, now + timedelta(days=7)) == 1
    runs = api.client.get(f"/api/v1/runs?workflow_id={wf['id']}", headers=api.h("viewer")).json()
    assert runs["total"] == 2
    assert {r["trigger_type"] for r in runs["items"]} == {"schedule"}


# ------------------------------------------------------------------------------ isolation


def test_runs_and_approvals_are_tenant_scoped(api: Api, triage: dict[str, Any]) -> None:
    run_id = api.start(triage["id"], TRIAGE).json()["id"]
    api.drain()
    [approval] = api.pending()
    globex = api.h("admin@globex.local")
    assert api.client.get(f"/api/v1/runs/{run_id}", headers=globex).status_code == 404
    assert api.client.get("/api/v1/runs", headers=globex).json()["total"] == 0
    assert api.client.get("/api/v1/approvals", headers=globex).json() == []
    for method, url, body in [
        ("get", f"/api/v1/approvals/{approval['id']}", None),
        ("post", f"/api/v1/approvals/{approval['id']}/approve", {}),
        ("post", f"/api/v1/approvals/{approval['id']}/reject", {"reason": "nope nope"}),
        ("post", f"/api/v1/runs/{run_id}/cancel", None),
        ("post", f"/api/v1/runs/{run_id}/replay", {}),
        ("post", f"/api/v1/workflows/{triage['id']}/runs", {"input": TRIAGE}),
    ]:
        r = api.client.request(method, url, headers=globex, json=body)
        assert r.status_code == 404, (method, url, r.status_code)
    assert api.run(run_id)["status"] == "waiting_approval"


def test_integrations_show_metadata_only(api: Api) -> None:
    rows = api.client.get("/api/v1/integrations", headers=api.h("viewer")).json()
    assert {r["connector"]: r["mode"] for r in rows} == {
        "email": "sandbox",
        "ticketing": "sandbox",
        "files": "sandbox",
        "crm": "dry_run",
    }
    assert all(
        set(c) == {"name", "env_var", "last_rotated_at"} for r in rows for c in r["credentials"]
    )
    crm = next(r for r in rows if r["connector"] == "crm")
    url = f"/api/v1/integrations/{crm['id']}"
    assert (
        api.client.patch(url, headers=api.h("editor"), json={"mode": "sandbox"}).status_code == 403
    )
    assert api.client.patch(url, headers=api.h("admin"), json={"mode": "live"}).status_code == 422
    r = api.client.patch(url, headers=api.h("admin"), json={"mode": "sandbox"})
    assert r.status_code == 200 and r.json()["mode"] == "sandbox"


def test_audit_trail_for_a_full_run(api: Api, triage: dict[str, Any]) -> None:
    run_id = api.start(triage["id"], TRIAGE).json()["id"]
    api.drain()
    api.decide(api.pending()[0]["id"])
    api.drain()
    api.decide(api.pending()[0]["id"])
    api.drain()
    assert api.run(run_id)["status"] == "succeeded"
    with api.maker() as db:
        actions = [
            a
            for a in db.scalars(select(AuditEvent.action).order_by(AuditEvent.id))
            if not a.startswith("auth.")
        ]
    tail = actions[actions.index("run.created") :]
    assert tail == [
        "run.created",
        "approval.requested",
        "approval.approved",
        "action.executed",
        "approval.requested",
        "approval.approved",
        "action.executed",
        "run.succeeded",
    ]
    with api.maker() as db:
        executed = db.scalars(
            select(AuditEvent).where(AuditEvent.action == "action.executed")
        ).all()
        # e-mail addresses in audit details are redacted
        assert all("dana.lee@example.com" not in str(e.details) for e in executed)


def test_session_helper(api: Api) -> None:
    with api.maker() as db:
        assert isinstance(db, Session)
