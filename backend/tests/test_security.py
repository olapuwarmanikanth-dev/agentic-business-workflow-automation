"""Security suite: cross-tenant access sweep, run-time limits, metrics access, retention, headers.

Related coverage elsewhere: login/role/token tests in test_auth_tenancy.py, tool scopes and
self-approval in test_engine.py, prompt injection in test_llm.py, webhooks in test_webhooks.py.
"""

from __future__ import annotations

import copy
import json
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from api_fixtures import EMAIL_TRIAGE, Api
from pydantic import SecretStr
from sqlalchemy import select, update

from app.cli import main as cli
from app.core.config import get_settings
from app.db.models import (
    Approval,
    AuditEvent,
    ConnectorAction,
    MockInboxMessage,
    StepRun,
    WorkflowRun,
)
from app.services.retention import PURGED, purge
from app.workflows.library import load_templates

INVOICE = load_templates()["invoice-extraction"]["sample_input"]
TRIAGE = load_templates()["inbound-email-triage"]["sample_input"]


def finish_invoice(api: Api) -> int:
    """Run the invoice template to success (two approvals) and return the run id."""
    wf = api.from_template("invoice-extraction")
    run_id: int = api.start(wf["id"], INVOICE).json()["id"]
    for _ in range(3):
        api.drain()
        for a in api.pending():
            api.decide(a["id"])
    api.drain()
    assert api.run(run_id)["status"] == "succeeded"
    return run_id


# ------------------------------------------------------------------ cross-tenant access sweep


def test_other_tenant_gets_404_on_every_resource(api: Api) -> None:
    wf = api.from_template("invoice-extraction")
    run_id = api.start(wf["id"], INVOICE).json()["id"]
    api.drain()
    [approval] = api.pending()
    integration = api.client.get("/api/v1/integrations", headers=api.h("admin")).json()[0]
    globex = api.h("admin@globex.local")
    calls: list[tuple[str, str, dict[str, Any] | None]] = [
        ("GET", f"/api/v1/workflows/{wf['id']}", None),
        ("PATCH", f"/api/v1/workflows/{wf['id']}", {"name": "pwned"}),
        ("POST", f"/api/v1/workflows/{wf['id']}/pause", None),
        ("GET", f"/api/v1/workflows/{wf['id']}/versions/1", None),
        ("POST", f"/api/v1/workflows/{wf['id']}/runs", {"input": INVOICE}),
        ("GET", f"/api/v1/runs/{run_id}", None),
        ("POST", f"/api/v1/runs/{run_id}/cancel", None),
        ("POST", f"/api/v1/runs/{run_id}/replay", {}),
        ("GET", f"/api/v1/approvals/{approval['id']}", None),
        ("POST", f"/api/v1/approvals/{approval['id']}/approve", {"reason": "x"}),
        ("POST", f"/api/v1/approvals/{approval['id']}/reject", {"reason": "nope"}),
        ("PATCH", f"/api/v1/integrations/{integration['id']}", {"mode": "sandbox"}),
    ]
    for method, url, body in calls:
        r = api.client.request(method, url, headers=globex, json=body)
        assert r.status_code == 404, (method, url, r.status_code, r.text)
    # Lists never leak the other tenant's rows either.
    assert api.client.get("/api/v1/runs", headers=globex).json()["total"] == 0
    assert api.client.get("/api/v1/approvals", headers=globex).json() == []
    # And nothing changed for Northwind.
    assert api.run(run_id)["status"] == "waiting_approval"
    assert api.pending()[0]["status"] == "pending"


# ------------------------------------------------------------------------ run-time limits


@pytest.mark.parametrize(
    ("limit", "counter"), [("max_llm_calls", "llm_calls"), ("max_tokens", "tokens_used")]
)
def test_per_run_limits_stop_the_run(api: Api, limit: str, counter: str) -> None:
    """A run whose budget is used up (for example by retries) stops before the next LLM call."""
    defn = copy.deepcopy(EMAIL_TRIAGE)
    defn["limits"][limit] = 3
    wf = api.created(definition=defn)
    r = api.client.post(f"/api/v1/workflows/{wf['id']}/versions/1/publish", headers=api.h("editor"))
    assert r.status_code == 200, r.text
    run_id = api.start(wf["id"], TRIAGE).json()["id"]
    with api.maker() as db:
        db.execute(update(WorkflowRun).where(WorkflowRun.id == run_id).values({counter: 3}))
        db.commit()
    api.drain()
    run = api.run(run_id)
    assert run["status"] in ("failed", "dead_letter")
    assert f"limits.{limit} (3)" in (run["error"] or "")
    assert run["llm_calls"] == (3 if limit == "max_llm_calls" else 0)  # no call was made
    assert all(s["step_id"] != "open_ticket" for s in run["steps"])


# --------------------------------------------------------------------------------- metrics


def test_metrics_disabled_without_token(api: Api) -> None:
    assert api.client.get("/metrics").status_code == 404


def test_metrics_require_the_token_and_leak_no_tenant_data(
    api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    token = "metrics-" + "t" * 32
    monkeypatch.setattr(get_settings(), "metrics_token", SecretStr(token))
    finish_invoice(api)
    assert api.client.get("/metrics").status_code == 401
    assert api.client.get("/metrics", headers={"Authorization": "Bearer wrong"}).status_code == 401
    jwt_user = api.h("admin")
    assert api.client.get("/metrics", headers=jwt_user).status_code == 401
    r = api.client.get("/metrics", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200
    assert 'wfauto_runs{status="succeeded"} 1' in r.text
    assert "wfauto_approvals_pending 0" in r.text
    assert "wfauto_llm_calls_total 1" in r.text
    for leak in ("Northwind", "northwind", "@", "INV-2026"):
        assert leak not in r.text


# ------------------------------------------------------------------------------- retention


def _age(api: Api, run_id: int, days: int) -> None:
    old = datetime.now(UTC) - timedelta(days=days)
    with api.maker() as db:
        db.execute(update(WorkflowRun).where(WorkflowRun.id == run_id).values(created_at=old))
        db.commit()


def test_retention_scrubs_content_and_keeps_metadata(api: Api) -> None:
    old_run = finish_invoice(api)
    new_run = api.start(api.from_template("inbound-email-triage")["id"], TRIAGE).json()["id"]
    api.drain()
    _age(api, old_run, 100)
    with api.maker() as db:
        db.add(
            MockInboxMessage(
                organization_id=api.orgs["northwind"],
                from_addr="a@example.com",
                to_addr="b@example.com",
                subject="old",
                body="old personal message",
                received_at=datetime.now(UTC) - timedelta(days=100),
            )
        )
        db.commit()
        hashes = sorted(
            db.scalars(select(Approval.payload_sha256).where(Approval.run_id == old_run))
        )

    before = api.run(old_run)["input"]
    with api.maker() as db:
        preview = purge(db, 90, dry_run=True)
    assert (preview.runs, preview.approvals, preview.connector_actions, preview.inbox) == (
        1,
        2,
        2,
        1,
    )
    assert api.run(old_run)["input"] == before  # dry run changed nothing

    with api.maker() as db:
        report = purge(db, 90)
    assert report.runs == 1 and report.step_runs >= 4
    old = api.run(old_run)
    assert old["input"] == PURGED and old["status"] == "succeeded"
    assert all(s["inputs"] is None and s["output"] is None for s in old["steps"])
    assert api.run(new_run)["input"] != PURGED  # recent runs untouched
    with api.maker() as db:
        approvals = list(db.scalars(select(Approval).where(Approval.run_id == old_run)))
        assert all(a.payload == PURGED and a.evidence == PURGED for a in approvals)
        assert sorted(a.payload_sha256 for a in approvals) == hashes
        ledger = list(db.scalars(select(ConnectorAction)))
        assert ledger and all(c.request == PURGED for c in ledger)  # keys kept: still exactly-once
        assert (
            db.scalar(select(MockInboxMessage.body).where(MockInboxMessage.subject == "old"))
            == "[purged]"
        )
        assert (
            db.scalar(select(AuditEvent).where(AuditEvent.action == "retention.purged")) is not None
        )
        assert db.scalar(select(StepRun.output).where(StepRun.run_id == new_run)) is not None

    with api.maker() as db:
        assert purge(db, 90).runs == 0  # idempotent


def test_retention_skips_unfinished_runs_and_cli_reports(
    api: Api, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    wf = api.from_template("invoice-extraction")
    run_id = api.start(wf["id"], INVOICE).json()["id"]
    api.drain()  # waiting for approval: not finished
    _age(api, run_id, 365)
    before = api.run(run_id)["input"]
    from app.db import session as db_session

    monkeypatch.setattr(db_session, "get_sessionmaker", lambda: api.maker)
    assert cli(["purge", "--days", "30", "--dry-run"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["dry_run"] is True and out["days"] == 30 and out["runs"] == 0
    assert api.run(run_id)["input"] == before


# -------------------------------------------------------------------------------- headers


def test_security_headers_on_api_responses(api: Api) -> None:
    r = api.client.get("/api/v1/auth/me", headers=api.h("viewer"))
    assert r.headers["X-Content-Type-Options"] == "nosniff"
    assert r.headers["X-Frame-Options"] == "DENY"
    assert "frame-ancestors 'none'" in r.headers["Content-Security-Policy"]
    assert r.headers["X-Request-ID"]
