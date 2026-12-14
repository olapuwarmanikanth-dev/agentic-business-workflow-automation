"""Workflow CRUD, versioning, publish, clone, pause/resume/archive and their audit trail."""

from __future__ import annotations

from typing import Any

from api_fixtures import Api, email_triage
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from app.db.models import AuditEvent


def _publish(api: Api, wf_id: int, n: int, who: str = "editor") -> Any:
    return api.client.post(f"/api/v1/workflows/{wf_id}/versions/{n}/publish", headers=api.h(who))


def _new_version(api: Api, wf_id: int, definition: dict[str, Any]) -> Any:
    return api.client.post(
        f"/api/v1/workflows/{wf_id}/versions",
        headers=api.h("editor"),
        json={"definition": definition},
    )


def test_create_stores_a_normalised_draft_with_steps(api: Api) -> None:
    wf = api.created()
    assert wf["status"] == "active" and wf["published_version_no"] is None
    assert wf["latest_version_no"] == 1 and wf["versions"][0]["state"] == "draft"
    v = api.client.get(f"/api/v1/workflows/{wf['id']}/versions/1", headers=api.h("viewer")).json()
    assert [(s["step_id"], s["kind"], s["requires_approval"]) for s in v["steps"]] == [
        ("classify", "agent", False),
        ("open_ticket", "tool", True),
    ]
    assert v["definition"]["steps"][0]["retry"] == {"max_attempts": 3, "backoff_seconds": 2.0}
    assert len(v["definition_sha256"]) == 64


def test_invalid_definition_is_rejected_with_readable_errors(api: Api) -> None:
    d = email_triage()
    d["steps"][1]["id"] = "classify"
    r = api.create(definition=d)
    assert r.status_code == 422
    detail = r.json()["detail"]
    assert detail["message"] == "The workflow definition is invalid"
    assert any("duplicate step id 'classify'" in e for e in detail["errors"])


def test_duplicate_key_conflicts(api: Api) -> None:
    api.created()
    assert api.create().status_code == 409


def test_bad_key_format(api: Api) -> None:
    assert api.create(key="Bad Key!").status_code == 422


def test_draft_edit_publish_and_immutability(api: Api) -> None:
    wf = api.created()
    url = f"/api/v1/workflows/{wf['id']}/versions/1"
    edited = email_triage(description="Edited draft")
    r = api.client.put(url, headers=api.h("editor"), json={"definition": edited})
    assert r.status_code == 200 and r.json()["definition"]["description"] == "Edited draft"
    sha = r.json()["definition_sha256"]

    r = _publish(api, wf["id"], 1)
    assert r.status_code == 200
    assert r.json()["state"] == "published" and r.json()["published_at"]
    assert r.json()["definition_sha256"] == sha

    # published versions are immutable and cannot be published twice
    assert (
        api.client.put(url, headers=api.h("editor"), json={"definition": edited}).status_code == 409
    )
    assert _publish(api, wf["id"], 1).status_code == 409
    detail = api.client.get(f"/api/v1/workflows/{wf['id']}", headers=api.h("viewer")).json()
    assert detail["published_version_no"] == 1


def test_new_version_retires_previous_and_rollback(api: Api) -> None:
    wf = api.created()
    assert _publish(api, wf["id"], 1).status_code == 200
    r = _new_version(api, wf["id"], email_triage(description="v2"))
    assert r.status_code == 201 and r.json()["version_no"] == 2 and r.json()["state"] == "draft"
    # only one draft at a time
    assert _new_version(api, wf["id"], email_triage()).status_code == 409

    assert _publish(api, wf["id"], 2).status_code == 200
    states = {
        v["version_no"]: v["state"]
        for v in api.client.get(f"/api/v1/workflows/{wf['id']}", headers=api.h("viewer")).json()[
            "versions"
        ]
    }
    assert states == {1: "retired", 2: "published"}

    # rollback: re-publish the retired version
    assert _publish(api, wf["id"], 1).status_code == 200
    detail = api.client.get(f"/api/v1/workflows/{wf['id']}", headers=api.h("viewer")).json()
    assert detail["published_version_no"] == 1
    assert {v["version_no"]: v["state"] for v in detail["versions"]} == {
        1: "published",
        2: "retired",
    }


def test_publish_is_blocked_by_semantic_errors(api: Api) -> None:
    # Northwind does not allow delete:files
    d = email_triage(permissions=["compute", "write:ticket", "delete:files"])
    d["steps"].append(
        {
            "id": "cleanup",
            "kind": "tool",
            "tool": "files.delete_document",
            "args": {"name": "x.txt"},
        }
    )
    wf = api.created(definition=d)  # drafts may be incomplete or not yet allowed
    r = _publish(api, wf["id"], 1)
    assert r.status_code == 422
    assert any("not allowed for this organization" in e for e in r.json()["detail"]["errors"])

    v = api.client.post(
        f"/api/v1/workflows/{wf['id']}/versions/1/validate", headers=api.h("viewer")
    ).json()
    assert v["valid"] is False and v["errors"] == r.json()["detail"]["errors"]
    detail = api.client.get(f"/api/v1/workflows/{wf['id']}", headers=api.h("viewer")).json()
    assert detail["published_version_no"] is None


def test_validate_endpoint_checks_without_saving(api: Api) -> None:
    ok = api.client.post(
        "/api/v1/workflows/validate", headers=api.h("viewer"), json={"definition": email_triage()}
    )
    assert ok.json() == {"valid": True, "errors": []}
    bad = api.client.post(
        "/api/v1/workflows/validate",
        headers=api.h("viewer"),
        json={"definition": email_triage(input_schema="nope")},
    )
    assert bad.json()["valid"] is False
    assert api.client.get("/api/v1/workflows", headers=api.h("viewer")).json() == []


def test_clone_copies_a_version_as_a_new_draft(api: Api) -> None:
    wf = api.created()
    _publish(api, wf["id"], 1)
    _new_version(api, wf["id"], email_triage(description="v2"))
    r = api.client.post(
        f"/api/v1/workflows/{wf['id']}/clone",
        headers=api.h("editor"),
        json={"key": "email-triage-copy", "name": "Copy of triage", "version_no": 1},
    )
    assert r.status_code == 201, r.text
    copy = r.json()
    assert copy["id"] != wf["id"] and copy["latest_version_no"] == 1
    assert copy["versions"][0]["state"] == "draft"
    v = api.client.get(f"/api/v1/workflows/{copy['id']}/versions/1", headers=api.h("viewer")).json()
    assert v["definition"]["name"] == "Copy of triage"
    assert "description" not in v["definition"] or v["definition"]["description"] == ""

    missing = api.client.post(
        f"/api/v1/workflows/{wf['id']}/clone",
        headers=api.h("editor"),
        json={"key": "another", "name": "x", "version_no": 9},
    )
    assert missing.status_code == 404


def test_pause_resume_archive_transitions(api: Api) -> None:
    wf = api.created()
    base = f"/api/v1/workflows/{wf['id']}"
    h = api.h("editor")
    assert api.client.post(f"{base}/resume", headers=h).status_code == 409
    assert api.client.post(f"{base}/pause", headers=h).json()["status"] == "paused"
    assert api.client.post(f"{base}/pause", headers=h).status_code == 409
    assert api.client.post(f"{base}/resume", headers=h).json()["status"] == "active"
    assert api.client.post(f"{base}/archive", headers=h).json()["status"] == "archived"
    assert api.client.post(f"{base}/resume", headers=h).status_code == 409
    assert _publish(api, wf["id"], 1).status_code == 409
    assert api.client.get("/api/v1/workflows", headers=h).json() == []
    archived = api.client.get("/api/v1/workflows?include_archived=true", headers=h).json()
    assert [w["id"] for w in archived] == [wf["id"]]


def test_patch_name_and_description(api: Api) -> None:
    wf = api.created()
    r = api.client.patch(
        f"/api/v1/workflows/{wf['id']}",
        headers=api.h("editor"),
        json={"name": "Renamed", "description": "New text"},
    )
    assert r.status_code == 200 and r.json()["name"] == "Renamed"
    bad = api.client.patch(
        f"/api/v1/workflows/{wf['id']}", headers=api.h("editor"), json={"status": "archived"}
    )
    assert bad.status_code == 422  # status changes only through the transition endpoints


def test_every_change_is_audited(api: Api, migrated_engine: Engine) -> None:
    wf = api.created()
    _publish(api, wf["id"], 1)
    api.client.post(f"/api/v1/workflows/{wf['id']}/pause", headers=api.h("editor"))
    with Session(migrated_engine) as db:
        events = db.scalars(
            select(AuditEvent).where(AuditEvent.entity_type == "workflow").order_by(AuditEvent.id)
        ).all()
    assert [e.action for e in events] == [
        "workflow.created",
        "workflow.published",
        "workflow.paused",
    ]
    assert all(e.organization_id == api.orgs["northwind"] and e.actor_id for e in events)
    assert events[1].details["version_no"] == 1 and len(events[1].details["sha256"]) == 64


def test_tool_registry_has_no_arbitrary_execution_tools(api: Api) -> None:
    tools = api.client.get("/api/v1/tools", headers=api.h("viewer")).json()
    names = {t["name"] for t in tools}
    assert "email.send" in names and "crm.issue_refund" in names
    forbidden = ("shell", "exec", "eval", "sql", "http", "fetch", "python", "command")
    assert not any(word in n for n in names for word in forbidden)
    for t in tools:
        assert t["requires_approval"] == t["side_effect"]
        assert t["input_schema"].get("additionalProperties") is False, t["name"]
