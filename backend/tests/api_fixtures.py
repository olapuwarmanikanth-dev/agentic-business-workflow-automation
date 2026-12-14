"""API test fixtures: clean DB per test, two seeded organizations, a login helper."""

from __future__ import annotations

import copy
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.core.ratelimit import limiter
from app.db.base import Base
from app.db.models import Organization
from app.db.session import get_db
from app.main import app
from app.seed import seed_base

PASSWORD = "test-password-123"

# A valid definition used across tests: classify an email, open a ticket for billing issues.
EMAIL_TRIAGE: dict[str, Any] = {
    "schema_version": "1.0",
    "name": "Inbound email triage",
    "trigger": {"type": "manual"},
    "input_schema": "email_message",
    "permissions": ["compute", "write:ticket"],
    "limits": {
        "max_run_seconds": 120,
        "max_llm_calls": 5,
        "max_tokens": 20000,
        "max_cost_usd": 0.1,
    },
    "steps": [
        {
            "id": "classify",
            "kind": "agent",
            "task": "classify",
            "output_schema": "email_triage",
            "inputs": {"subject": "$.trigger.subject", "body": "$.trigger.body"},
            "fallback": "keyword_email_classifier",
            "owner": "support-lead",
        },
        {
            "id": "open_ticket",
            "kind": "tool",
            "tool": "ticketing.create_ticket",
            "when": {"path": "$.steps.classify.output.category", "op": "in", "value": ["billing"]},
            "args": {
                "title": "$.steps.classify.output.summary",
                "priority": "$.steps.classify.output.priority",
                "queue": "billing",
                "customer_email": "$.trigger.from",
            },
        },
    ],
}


def email_triage(**overrides: Any) -> dict[str, Any]:
    d = copy.deepcopy(EMAIL_TRIAGE)
    d.update(overrides)
    return d


class Api:
    def __init__(self, client: TestClient, orgs: dict[str, int]) -> None:
        self.client = client
        self.orgs = orgs
        self._tokens: dict[tuple[str, str | None], str] = {}

    def login(self, email: str, org: str | None = None, password: str = PASSWORD) -> Any:
        body: dict[str, Any] = {"email": email, "password": password}
        if org is not None:
            body["organization_id"] = self.orgs[org]
        r = self.client.post("/api/v1/auth/login", json=body)
        limiter.reset()
        return r

    def token(self, who: str, org: str | None = None) -> str:
        """`who` is a role in Northwind (admin/editor/approver/viewer) or a full email."""
        email = who if "@" in who else f"{who}@demo.local"
        key = (email, org)
        if key not in self._tokens:
            r = self.login(email, org)
            assert r.status_code == 200, r.text
            self._tokens[key] = r.json()["access_token"]
        return self._tokens[key]

    def h(self, who: str = "admin", org: str | None = None) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token(who, org)}"}

    def create(
        self,
        who: str = "editor",
        key: str = "email-triage",
        definition: dict[str, Any] | None = None,
    ) -> Any:
        return self.client.post(
            "/api/v1/workflows",
            headers=self.h(who),
            json={"key": key, "name": "Email triage", "definition": definition or email_triage()},
        )

    def created(self, **kw: Any) -> dict[str, Any]:
        r = self.create(**kw)
        assert r.status_code == 201, r.text
        out: dict[str, Any] = r.json()
        return out


@pytest.fixture
def api(migrated_engine: Engine) -> Iterator[Api]:
    tables = ", ".join(t.name for t in Base.metadata.sorted_tables)
    with migrated_engine.begin() as conn:
        conn.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))
    with Session(migrated_engine) as db:
        seed_base(db, PASSWORD)
        db.commit()
        orgs = {o.slug: o.id for o in db.scalars(select(Organization))}

    maker = sessionmaker(bind=migrated_engine, expire_on_commit=False)

    def _db() -> Iterator[Session]:
        with maker() as s:
            yield s

    app.dependency_overrides[get_db] = _db
    limiter.reset()
    try:
        yield Api(TestClient(app), orgs)
    finally:
        app.dependency_overrides.clear()
        limiter.reset()
