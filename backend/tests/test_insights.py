"""Dashboard metrics, audit log and sandbox views: values, roles, tenant isolation."""

from __future__ import annotations

from api_fixtures import Api

from app.workflows.library import load_templates

TRIAGE = load_templates()["inbound-email-triage"]["sample_input"]


def finish_all(api: Api) -> None:
    """Drain the queue, approving every pending action, until nothing is left."""
    for _ in range(10):
        api.drain()
        pending = api.pending()
        if not pending:
            return
        for a in pending:
            assert api.decide(a["id"]).status_code == 200


def test_dashboard_empty_org(api: Api) -> None:
    r = api.client.get("/api/v1/dashboard", headers=api.h("viewer"))
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["runs_total"] == 0 and d["success_rate"] is None and d["llm_calls"] == 0
    assert d["avg_duration_seconds"] is None and d["fallback_rate"] is None
    assert d["provider"] == "mock"


def test_dashboard_counts_runs_usage_and_approvals(api: Api) -> None:
    wf = api.from_template("inbound-email-triage")
    run_id = api.start(wf["id"], TRIAGE).json()["id"]
    api.drain()
    waiting = len(api.pending())
    d = api.client.get("/api/v1/dashboard", headers=api.h("viewer")).json()
    assert d["active_workflows"] == 1 and d["runs_total"] == 1
    assert d["approvals_waiting"] == waiting
    assert d["llm_calls"] >= 1

    finish_all(api)
    assert api.run(run_id)["status"] == "succeeded"
    d = api.client.get("/api/v1/dashboard", headers=api.h("viewer")).json()
    assert d["runs_by_status"] == {"succeeded": 1}
    assert d["success_rate"] == 1.0 and d["failure_rate"] == 0.0
    assert d["approvals_waiting"] == 0
    assert d["avg_duration_seconds"] is not None and d["avg_duration_seconds"] >= 0
    assert d["cost_usd"] in (None, 0.0)  # mock provider has no price

    other = api.client.get("/api/v1/dashboard", headers=api.h("admin@globex.local")).json()
    assert other["runs_total"] == 0 and other["active_workflows"] == 0


def test_dashboard_window_is_validated(api: Api) -> None:
    for days in (0, 91):
        r = api.client.get(f"/api/v1/dashboard?days={days}", headers=api.h("viewer"))
        assert r.status_code == 422


def test_audit_is_admin_only_and_tenant_scoped(api: Api) -> None:
    wf = api.from_template("inbound-email-triage")
    for who in ("viewer", "editor", "approver"):
        assert api.client.get("/api/v1/audit", headers=api.h(who)).status_code == 403
    r = api.client.get("/api/v1/audit?entity_type=workflow", headers=api.h("admin"))
    assert r.status_code == 200, r.text
    page = r.json()
    assert page["total"] >= 1
    assert all(e["entity_type"] == "workflow" for e in page["items"])
    assert any(e["entity_id"] == str(wf["id"]) for e in page["items"])
    assert any(e["actor_email"] == "editor@demo.local" for e in page["items"])
    ids = [e["id"] for e in page["items"]]
    assert ids == sorted(ids, reverse=True)

    globex = api.client.get("/api/v1/audit", headers=api.h("admin@globex.local")).json()
    assert all(
        e["entity_id"] != str(wf["id"]) for e in globex["items"] if e["entity_type"] == "workflow"
    )


def test_audit_action_prefix_filter_and_paging(api: Api) -> None:
    api.from_template("inbound-email-triage")
    api.from_template("invoice-extraction")
    r = api.client.get("/api/v1/audit?action=workflow.&page_size=1", headers=api.h("admin"))
    page = r.json()
    assert page["page_size"] == 1 and len(page["items"]) == 1 and page["total"] >= 2
    assert page["items"][0]["action"].startswith("workflow.")


def test_sandbox_views_are_tenant_scoped(api: Api) -> None:
    tickets = api.client.get("/api/v1/sandbox/tickets", headers=api.h("viewer"))
    assert tickets.status_code == 200
    assert len(tickets.json()) == 4  # seeded synthetic tickets
    assert {"id", "title", "priority", "queue", "status"} <= set(tickets.json()[0])
    crm = api.client.get("/api/v1/sandbox/crm", headers=api.h("viewer")).json()
    assert len(crm) == 3
    for kind in ("inbox", "outbox", "refunds", "files"):
        r = api.client.get(f"/api/v1/sandbox/{kind}", headers=api.h("viewer"))
        assert r.status_code == 200 and r.json() == []
    globex = api.client.get("/api/v1/sandbox/tickets", headers=api.h("admin@globex.local"))
    assert globex.json() == []
    assert api.client.get("/api/v1/sandbox/secrets", headers=api.h("viewer")).status_code == 422
    assert api.client.get("/api/v1/sandbox/tickets").status_code == 401


def test_sandbox_shows_side_effects_of_a_run(api: Api) -> None:
    r = api.client.post(
        "/api/v1/sandbox/inbox",
        headers=api.h("editor"),
        json={**TRIAGE, "to": "support@northwind.example"},
    )
    assert r.status_code == 201, r.text
    inbox = api.client.get("/api/v1/sandbox/inbox", headers=api.h("viewer")).json()
    assert len(inbox) == 1 and inbox[0]["subject"] == TRIAGE["subject"]


def test_run_report_download(api: Api) -> None:
    wf = api.from_template("inbound-email-triage")
    run_id = api.start(wf["id"], TRIAGE).json()["id"]
    finish_all(api)
    r = api.client.get(f"/api/v1/runs/{run_id}/report", headers=api.h("viewer"))
    assert r.status_code == 200
    assert r.headers["content-disposition"] == f'attachment; filename="run-{run_id}-report.json"'
    report = r.json()
    assert report["run"]["id"] == run_id and report["run"]["status"] == "succeeded"
    assert len(report["definition_sha256"]) == 64
    assert report["run"]["steps"] and all("duration_ms" in s for s in report["run"]["steps"])
    actions = [e["action"] for e in report["audit_events"]]
    assert actions[0] == "run.created" and "run.succeeded" in actions
    other = api.client.get(f"/api/v1/runs/{run_id}/report", headers=api.h("admin@globex.local"))
    assert other.status_code == 404
