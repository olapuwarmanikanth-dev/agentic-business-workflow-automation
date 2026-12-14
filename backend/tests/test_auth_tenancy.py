"""Authentication, organization context, role checks and cross-tenant isolation."""

from __future__ import annotations

from typing import Any

import jwt
import pytest
from api_fixtures import Api
from sqlalchemy import Engine, delete, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.models import AuditEvent, Membership, User


def test_login_returns_org_and_role(api: Api) -> None:
    r = api.login("editor@demo.local")
    assert r.status_code == 200
    body = r.json()
    assert body["organization_id"] == api.orgs["northwind"] and body["role"] == "editor"
    claims = jwt.decode(body["access_token"], options={"verify_signature": False})
    assert claims["org"] == api.orgs["northwind"]
    assert "role" not in claims  # role is never trusted from the token


def test_login_failures_are_uniform_and_audited(api: Api, migrated_engine: Engine) -> None:
    wrong = api.login("editor@demo.local", password="nope")
    unknown = api.login("nobody@demo.local")
    not_member = api.login("editor@demo.local", org="globex")
    for r in (wrong, unknown, not_member):
        assert r.status_code == 401 and r.json()["detail"] == "Invalid credentials"
    with Session(migrated_engine) as db:
        failed = db.scalars(select(AuditEvent).where(AuditEvent.action == "auth.login_failed"))
        assert len(list(failed)) == 3


def test_login_is_rate_limited(api: Api) -> None:
    body = {"email": "editor@demo.local", "password": "nope"}
    codes = [api.client.post("/api/v1/auth/login", json=body).status_code for _ in range(6)]
    assert codes[:5] == [401] * 5 and codes[5] == 429


def test_login_rate_limit_is_configurable(api: Api, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "login_rate_limit_per_minute", 2)
    body = {"email": "editor@demo.local", "password": "nope"}
    codes = [api.client.post("/api/v1/auth/login", json=body).status_code for _ in range(3)]
    assert codes == [401, 401, 429]


def test_missing_tampered_or_expired_tokens_are_rejected(api: Api) -> None:
    assert api.client.get("/api/v1/auth/me").status_code == 401
    good = api.token("viewer")
    tampered = good[:-2] + ("A" if good[-2] != "A" else "B") + good[-1]
    s = get_settings()
    forged = jwt.encode(
        {"sub": "1", "org": api.orgs["globex"], "exp": 4102444800},
        "not-the-server-secret-but-long-enough-for-hs256",
        algorithm=s.jwt_algorithm,
    )
    expired = jwt.encode(
        {"sub": "1", "org": api.orgs["northwind"], "exp": 1},
        s.jwt_secret.get_secret_value(),
        algorithm=s.jwt_algorithm,
    )
    no_org = jwt.encode(
        {"sub": "1", "exp": 4102444800}, s.jwt_secret.get_secret_value(), algorithm=s.jwt_algorithm
    )
    for token in (tampered, forged, expired, no_org):
        r = api.client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
        assert r.status_code == 401, token


def test_me_lists_memberships_and_switch_org(api: Api) -> None:
    me = api.client.get("/api/v1/auth/me", headers=api.h("admin")).json()
    assert me["role"] == "admin" and me["organization_name"] == "Northwind Demo"
    assert {m["organization_name"]: m["role"] for m in me["memberships"]} == {
        "Northwind Demo": "admin",
        "Globex Sandbox": "viewer",
    }
    r = api.client.post(
        "/api/v1/auth/switch-org",
        headers=api.h("admin"),
        json={"organization_id": api.orgs["globex"]},
    )
    assert r.status_code == 200 and r.json()["role"] == "viewer"
    token = r.json()["access_token"]
    me2 = api.client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"}).json()
    assert me2["organization_name"] == "Globex Sandbox" and me2["role"] == "viewer"


def test_cannot_switch_to_an_org_without_membership(api: Api) -> None:
    r = api.client.post(
        "/api/v1/auth/switch-org",
        headers=api.h("editor"),
        json={"organization_id": api.orgs["globex"]},
    )
    assert r.status_code == 404


def test_removed_membership_revokes_existing_token(api: Api, migrated_engine: Engine) -> None:
    headers = api.h("editor")
    assert api.client.get("/api/v1/workflows", headers=headers).status_code == 200
    with Session(migrated_engine) as db:
        uid = db.scalar(select(User.id).where(User.email == "editor@demo.local"))
        db.execute(delete(Membership).where(Membership.user_id == uid))
        db.commit()
    assert api.client.get("/api/v1/workflows", headers=headers).status_code == 401


def test_role_downgrade_takes_effect_immediately(api: Api, migrated_engine: Engine) -> None:
    headers = api.h("editor")
    with Session(migrated_engine) as db:
        uid = db.scalar(select(User.id).where(User.email == "editor@demo.local"))
        m = db.scalar(select(Membership).where(Membership.user_id == uid))
        assert m is not None
        m.role = "viewer"
        db.commit()
    assert api.create(who="editor").status_code == 403
    assert api.client.get("/api/v1/workflows", headers=headers).status_code == 200


def test_roles_for_workflow_changes(api: Api) -> None:
    assert api.create(who="viewer").status_code == 403
    assert api.create(who="approver").status_code == 403
    wf = api.created(who="editor")
    for who in ("viewer", "approver"):
        r = api.client.post(f"/api/v1/workflows/{wf['id']}/versions/1/publish", headers=api.h(who))
        assert r.status_code == 403
        assert (
            api.client.post(f"/api/v1/workflows/{wf['id']}/pause", headers=api.h(who)).status_code
            == 403
        )
        # but every role can read
        assert (
            api.client.get(f"/api/v1/workflows/{wf['id']}", headers=api.h(who)).status_code == 200
        )


def test_other_organizations_workflows_are_invisible(api: Api) -> None:
    wf = api.created(who="editor")
    globex = api.h("admin@globex.local")
    assert api.client.get("/api/v1/workflows", headers=globex).json() == []
    base = f"/api/v1/workflows/{wf['id']}"
    attempts: list[tuple[str, str, dict[str, Any] | None]] = [
        ("get", base, None),
        ("patch", base, {"name": "hijacked"}),
        ("post", f"{base}/pause", None),
        ("post", f"{base}/clone", {"key": "stolen", "name": "Stolen"}),
        ("get", f"{base}/versions/1", None),
        ("put", f"{base}/versions/1", {"definition": {}}),
        ("post", f"{base}/versions/1/validate", None),
        ("post", f"{base}/versions/1/publish", None),
        ("post", f"{base}/versions", {"definition": {}}),
    ]
    for method, url, body in attempts:
        r = api.client.request(method, url, headers=globex, json=body)
        assert r.status_code == 404, (method, url, r.status_code)
    # and nothing changed
    detail = api.client.get(base, headers=api.h("viewer")).json()
    assert detail["name"] == "Email triage" and detail["status"] == "active"
    assert detail["versions"][0]["state"] == "draft"


def test_same_key_allowed_in_different_organizations(api: Api) -> None:
    api.created(who="editor", key="shared-key")
    r = api.client.post(
        "/api/v1/workflows",
        headers=api.h("admin@globex.local"),
        json={
            "key": "shared-key",
            "name": "Globex copy",
            "definition": {
                "name": "Globex copy",
                "trigger": {"type": "manual"},
                "input_schema": "email_message",
                "permissions": ["compute"],
                "steps": [
                    {
                        "id": "classify",
                        "kind": "agent",
                        "task": "classify",
                        "output_schema": "email_triage",
                    }
                ],
            },
        },
    )
    assert r.status_code == 201, r.text
