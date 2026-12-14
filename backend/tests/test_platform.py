"""Migrations, seed, secret handling, log redaction and HTTP basics."""

from __future__ import annotations

import json
import logging

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from api_fixtures import PASSWORD, Api
from fastapi.testclient import TestClient
from sqlalchemy import Engine, func, inspect, select
from sqlalchemy.orm import Session

from alembic import command
from app.core.config import DEFAULT_JWT_SECRET, DEFAULT_WEBHOOK_SECRET, Settings
from app.core.logging import JsonFormatter, redact
from app.db.base import Base
from app.db.models import CredentialMetadata, Membership, Organization, ToolRegistryEntry, User
from app.main import app
from app.seed import alembic_config, seed_base
from app.tools.registry import TOOLS

REQUIRED_TABLES = {
    "users",
    "organizations",
    "memberships",
    "workflows",
    "workflow_versions",
    "workflow_steps",
    "workflow_runs",
    "step_runs",
    "tool_registry",
    "approvals",
    "integration_accounts",
    "credentials_metadata",
    "audit_events",
    "usage_records",
}


def test_migration_matches_models_and_has_required_tables(migrated_engine: Engine) -> None:
    with migrated_engine.connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn), Base.metadata)
    assert diff == []
    assert set(inspect(migrated_engine).get_table_names()) >= REQUIRED_TABLES


def test_migration_downgrades_and_upgrades_cleanly(migrated_engine: Engine, db_url: str) -> None:
    cfg = alembic_config(db_url)
    cfg.attributes["configure_logger"] = False
    command.downgrade(cfg, "base")
    assert set(inspect(migrated_engine).get_table_names()) <= {"alembic_version"}
    command.upgrade(cfg, "head")
    assert set(inspect(migrated_engine).get_table_names()) >= REQUIRED_TABLES


def test_seed_is_idempotent(api: Api, migrated_engine: Engine) -> None:
    with Session(migrated_engine) as db:
        seed_base(db, PASSWORD)
        db.commit()
        assert db.scalar(select(func.count()).select_from(Organization)) == 2
        assert db.scalar(select(func.count()).select_from(User)) == 5
        assert db.scalar(select(func.count()).select_from(Membership)) == 6
        assert db.scalar(select(func.count()).select_from(ToolRegistryEntry)) == len(TOOLS)
        assert db.scalar(select(func.count()).select_from(CredentialMetadata)) == 8


def test_no_raw_secrets_in_application_tables(api: Api, migrated_engine: Engine) -> None:
    columns = {c["name"] for c in inspect(migrated_engine).get_columns("credentials_metadata")}
    assert columns == {"id", "integration_account_id", "name", "env_var", "last_rotated_at"}
    with Session(migrated_engine) as db:
        for cred in db.scalars(select(CredentialMetadata)):
            assert cred.env_var.isupper() and cred.env_var.endswith("_API_KEY")
        for user in db.scalars(select(User)):
            assert user.password_hash.startswith("$argon2") and PASSWORD not in user.password_hash


def test_production_guard_rejects_default_or_short_secrets() -> None:
    strong = "x" * 40
    for weak in (DEFAULT_JWT_SECRET, "short-secret"):
        with pytest.raises(ValueError, match="JWT_SECRET"):
            Settings(app_env="production", jwt_secret=weak, webhook_master_secret=strong)
    with pytest.raises(ValueError, match="WEBHOOK_MASTER_SECRET"):
        Settings(
            app_env="production",
            jwt_secret=strong,
            webhook_master_secret=DEFAULT_WEBHOOK_SECRET,
        )
    with pytest.raises(ValueError, match="CORS"):
        Settings(
            app_env="production",
            jwt_secret=strong,
            webhook_master_secret=strong,
            cors_origins=["*"],
        )
    ok = Settings(app_env="production", jwt_secret=strong, webhook_master_secret=strong)
    assert ok.app_env == "production"


def test_postgres_url_is_normalised() -> None:
    s = Settings(database_url="postgres://u:p@h:5432/db")
    assert s.database_url == "postgresql+psycopg://u:p@h:5432/db"


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("Authorization: Bearer abc.def.ghi", "Bearer [REDACTED]"),
        ("key sk-ant-api03-AAAABBBBCCCCDDDD", "[REDACTED_KEY]"),
        ("password=hunter2", "password=[REDACTED]"),
        ("mail jane.doe@example.com now", "[EMAIL]"),
        ("card 4111 1111 1111 1111", "[CARD]"),
        ("call +44 20 7946 0958", "[PHONE]"),
        ("call (555) 010-2233", "[PHONE]"),
    ],
)
def test_redaction(raw: str, expected: str) -> None:
    assert expected in redact(raw)


@pytest.mark.parametrize("safe", ["2026-12-14", "INV-2026-0042", "order 12345", "v1.2.3"])
def test_redaction_leaves_ordinary_values(safe: str) -> None:
    assert redact(safe) == safe


def test_json_logs_redact_message_and_extras() -> None:
    record = logging.makeLogRecord(
        {"msg": "login by jane@example.com", "levelname": "INFO", "token": "token=abc123"}
    )
    out = json.loads(JsonFormatter().format(record))
    assert "jane@example.com" not in json.dumps(out)
    assert "abc123" not in json.dumps(out)


def test_health_and_security_headers() -> None:
    client = TestClient(app)
    r = client.get("/health")
    assert r.status_code == 200 and r.json() == {"status": "ok"}
    assert r.headers["X-Content-Type-Options"] == "nosniff"
    assert r.headers["X-Frame-Options"] == "DENY"
    assert len(r.headers["X-Request-ID"]) == 12


def test_ready_reports_database(api: Api) -> None:
    assert api.client.get("/ready").json() == {"status": "ready"}
