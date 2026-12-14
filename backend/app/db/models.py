"""SQLAlchemy models. Every tenant-owned row carries organization_id (see docs/data-model.md)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, utcnow

ROLES = ("admin", "editor", "approver", "viewer")
WORKFLOW_STATUSES = ("active", "paused", "archived")
VERSION_STATES = ("draft", "published", "retired")
RUN_STATUSES = (
    "queued",
    "running",
    "waiting_approval",
    "succeeded",
    "failed",
    "dead_letter",
    "cancelled",
    "rejected",
)
TERMINAL_RUN_STATUSES = ("succeeded", "failed", "dead_letter", "cancelled", "rejected")
STEP_STATUSES = (
    "running",
    "succeeded",
    "skipped",
    "retry_scheduled",
    "failed",
    "dead_letter",
    "waiting_approval",
    "rejected",
    "cancelled",
)
APPROVAL_STATUSES = ("pending", "approved", "rejected", "cancelled")
MODES = ("dry_run", "sandbox")
CONNECTORS = ("email", "crm", "ticketing", "files")


def _in(values: tuple[str, ...]) -> str:
    return "(" + ", ".join(f"'{v}'" for v in values) + ")"


def _ts(nullable: bool = False) -> Mapped[Any]:
    if nullable:
        return mapped_column(DateTime(timezone=True), nullable=True)
    return mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


# Tenancy and identity -----------------------------------------------------------------------
class Organization(Base):
    __tablename__ = "organizations"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    slug: Mapped[str] = mapped_column(String(60), unique=True)
    paused: Mapped[bool] = mapped_column(Boolean, default=False)  # per-org kill switch
    allowed_scopes: Mapped[list[str]] = mapped_column(JSONB, default=list)
    max_concurrent_runs: Mapped[int] = mapped_column(Integer, default=5)
    daily_token_budget: Mapped[int] = mapped_column(Integer, default=200_000)
    daily_cost_budget_usd: Mapped[float] = mapped_column(Float, default=5.0)
    created_at: Mapped[datetime] = _ts()


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(254), unique=True)
    full_name: Mapped[str] = mapped_column(String(120))
    password_hash: Mapped[str] = mapped_column(String(255))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = _ts()


class Membership(Base):
    __tablename__ = "memberships"
    __table_args__ = (
        UniqueConstraint("user_id", "organization_id"),
        CheckConstraint(f"role IN {_in(ROLES)}", name="role"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), index=True)
    role: Mapped[str] = mapped_column(String(16))
    organization: Mapped[Organization] = relationship()


# Workflows ----------------------------------------------------------------------------------
class Workflow(Base):
    __tablename__ = "workflows"
    __table_args__ = (
        UniqueConstraint("organization_id", "key"),
        CheckConstraint(f"status IN {_in(WORKFLOW_STATUSES)}", name="status"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), index=True)
    key: Mapped[str] = mapped_column(String(60))
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str] = mapped_column(Text, default="")
    template: Mapped[str | None] = mapped_column(String(60))
    status: Mapped[str] = mapped_column(String(16), default="active")
    published_version_id: Mapped[int | None] = mapped_column(
        ForeignKey("workflow_versions.id", use_alter=True, name="fk_workflows_published_version")
    )
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts()


class WorkflowVersion(Base):
    __tablename__ = "workflow_versions"
    __table_args__ = (
        UniqueConstraint("workflow_id", "version_no"),
        CheckConstraint(f"state IN {_in(VERSION_STATES)}", name="state"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    workflow_id: Mapped[int] = mapped_column(ForeignKey("workflows.id"), index=True)
    version_no: Mapped[int] = mapped_column(Integer)
    state: Mapped[str] = mapped_column(String(16), default="draft")
    definition: Mapped[dict[str, Any]] = mapped_column(JSONB)
    definition_sha256: Mapped[str] = mapped_column(String(64))
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = _ts()
    published_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    published_at: Mapped[datetime | None] = _ts(nullable=True)


class WorkflowStep(Base):
    """Denormalised view of a version's steps (for queries and the visual view)."""

    __tablename__ = "workflow_steps"
    __table_args__ = (UniqueConstraint("version_id", "step_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    version_id: Mapped[int] = mapped_column(
        ForeignKey("workflow_versions.id", ondelete="CASCADE"), index=True
    )
    position: Mapped[int] = mapped_column(Integer)
    step_id: Mapped[str] = mapped_column(String(60))
    kind: Mapped[str] = mapped_column(String(16))
    tool_name: Mapped[str | None] = mapped_column(String(80))
    task: Mapped[str | None] = mapped_column(String(32))
    requires_approval: Mapped[bool] = mapped_column(Boolean, default=False)


class ToolRegistryEntry(Base):
    __tablename__ = "tool_registry"
    name: Mapped[str] = mapped_column(String(80), primary_key=True)
    description: Mapped[str] = mapped_column(Text)
    scope: Mapped[str] = mapped_column(String(32))
    side_effect: Mapped[bool] = mapped_column(Boolean)
    input_schema: Mapped[dict[str, Any]] = mapped_column(JSONB)
    timeout_seconds: Mapped[int] = mapped_column(Integer)


# Execution ----------------------------------------------------------------------------------
class WorkflowRun(Base):
    __tablename__ = "workflow_runs"
    __table_args__ = (
        UniqueConstraint("workflow_id", "idempotency_key"),
        CheckConstraint(f"status IN {_in(RUN_STATUSES)}", name="status"),
        CheckConstraint(f"mode IN {_in(MODES)}", name="mode"),
        Index("ix_workflow_runs_queue", "status", "next_run_at"),
        Index("ix_workflow_runs_org_created", "organization_id", "created_at"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), index=True)
    workflow_id: Mapped[int] = mapped_column(ForeignKey("workflows.id"), index=True)
    version_id: Mapped[int] = mapped_column(ForeignKey("workflow_versions.id"))
    status: Mapped[str] = mapped_column(String(20), default="queued")
    trigger_type: Mapped[str] = mapped_column(String(16))
    input: Mapped[dict[str, Any]] = mapped_column(JSONB)
    idempotency_key: Mapped[str | None] = mapped_column(String(120))
    mode: Mapped[str] = mapped_column(String(16), default="dry_run")
    error: Mapped[str | None] = mapped_column(Text)
    error_step_id: Mapped[str | None] = mapped_column(String(60))
    next_run_at: Mapped[datetime] = _ts()
    lease_until: Mapped[datetime | None] = _ts(nullable=True)
    llm_calls: Mapped[int] = mapped_column(Integer, default=0)
    tokens_used: Mapped[int] = mapped_column(Integer, default=0)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    replay_of_run_id: Mapped[int | None] = mapped_column(ForeignKey("workflow_runs.id"))
    replay_from_step: Mapped[str | None] = mapped_column(String(60))
    created_at: Mapped[datetime] = _ts()
    started_at: Mapped[datetime | None] = _ts(nullable=True)
    finished_at: Mapped[datetime | None] = _ts(nullable=True)


class StepRun(Base):
    __tablename__ = "step_runs"
    __table_args__ = (
        UniqueConstraint("run_id", "step_id", "attempt"),
        CheckConstraint(f"status IN {_in(STEP_STATUSES)}", name="status"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(
        ForeignKey("workflow_runs.id", ondelete="CASCADE"), index=True
    )
    step_id: Mapped[str] = mapped_column(String(60))
    position: Mapped[int] = mapped_column(Integer)
    attempt: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[str] = mapped_column(String(20))
    inputs: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    output: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    error: Mapped[str | None] = mapped_column(Text)
    error_kind: Mapped[str | None] = mapped_column(String(16))  # transient | permanent
    used_fallback: Mapped[bool] = mapped_column(Boolean, default=False)
    started_at: Mapped[datetime] = _ts()
    finished_at: Mapped[datetime | None] = _ts(nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(Integer)


class Approval(Base):
    __tablename__ = "approvals"
    __table_args__ = (
        CheckConstraint(f"status IN {_in(APPROVAL_STATUSES)}", name="status"),
        Index("ix_approvals_org_status", "organization_id", "status"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"))
    run_id: Mapped[int] = mapped_column(ForeignKey("workflow_runs.id"), index=True)
    step_run_id: Mapped[int] = mapped_column(ForeignKey("step_runs.id"), unique=True)
    step_id: Mapped[str] = mapped_column(String(60))
    tool_name: Mapped[str] = mapped_column(String(80))
    target: Mapped[str] = mapped_column(String(255))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    payload_sha256: Mapped[str] = mapped_column(String(64))
    evidence: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    status: Mapped[str] = mapped_column(String(16), default="pending")
    requested_at: Mapped[datetime] = _ts()
    decided_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    decided_at: Mapped[datetime | None] = _ts(nullable=True)
    reason: Mapped[str | None] = mapped_column(Text)


# Integrations --------------------------------------------------------------------------------
class IntegrationAccount(Base):
    __tablename__ = "integration_accounts"
    __table_args__ = (
        UniqueConstraint("organization_id", "connector"),
        CheckConstraint(f"connector IN {_in(CONNECTORS)}", name="connector"),
        CheckConstraint(f"mode IN {_in(MODES)}", name="mode"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), index=True)
    connector: Mapped[str] = mapped_column(String(16))
    name: Mapped[str] = mapped_column(String(120))
    mode: Mapped[str] = mapped_column(String(16), default="dry_run")
    created_at: Mapped[datetime] = _ts()


class CredentialMetadata(Base):
    """A reference to a secret held in the environment. Never the secret itself."""

    __tablename__ = "credentials_metadata"
    id: Mapped[int] = mapped_column(primary_key=True)
    integration_account_id: Mapped[int] = mapped_column(
        ForeignKey("integration_accounts.id"), index=True
    )
    name: Mapped[str] = mapped_column(String(80))
    env_var: Mapped[str] = mapped_column(String(80))
    last_rotated_at: Mapped[datetime | None] = _ts(nullable=True)


class AuditEvent(Base):
    """Append-only audit log."""

    __tablename__ = "audit_events"
    __table_args__ = (
        Index("ix_audit_events_org_created", "organization_id", "created_at"),
        Index("ix_audit_events_entity", "entity_type", "entity_id"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int | None] = mapped_column(ForeignKey("organizations.id"))
    actor_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    action: Mapped[str] = mapped_column(String(64))
    entity_type: Mapped[str] = mapped_column(String(32))
    entity_id: Mapped[str] = mapped_column(String(64))
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = _ts()


class UsageRecord(Base):
    __tablename__ = "usage_records"
    __table_args__ = (Index("ix_usage_records_org_created", "organization_id", "created_at"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"))
    run_id: Mapped[int] = mapped_column(ForeignKey("workflow_runs.id"), index=True)
    step_run_id: Mapped[int | None] = mapped_column(ForeignKey("step_runs.id"))
    provider: Mapped[str] = mapped_column(String(32))
    model: Mapped[str] = mapped_column(String(64))
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cost_usd: Mapped[float | None] = mapped_column(Float)
    latency_ms: Mapped[int] = mapped_column(Integer, default=0)
    used_fallback: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = _ts()


# Mock connector sandbox ---------------------------------------------------------------------
class ConnectorAction(Base):
    """Exactly-once ledger for side effects: one row per idempotency key."""

    __tablename__ = "connector_actions"
    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), index=True)
    idempotency_key: Mapped[str] = mapped_column(String(120), unique=True)
    tool_name: Mapped[str] = mapped_column(String(80))
    request: Mapped[dict[str, Any]] = mapped_column(JSONB)
    result: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = _ts()


class MockInboxMessage(Base):
    __tablename__ = "mock_inbox"
    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), index=True)
    from_addr: Mapped[str] = mapped_column(String(254))
    to_addr: Mapped[str] = mapped_column(String(254))
    subject: Mapped[str] = mapped_column(String(255))
    body: Mapped[str] = mapped_column(Text)
    received_at: Mapped[datetime] = _ts()


class MockOutboxEmail(Base):
    __tablename__ = "mock_outbox"
    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), index=True)
    run_id: Mapped[int | None] = mapped_column(ForeignKey("workflow_runs.id"))
    to_addr: Mapped[str] = mapped_column(String(254))
    subject: Mapped[str] = mapped_column(String(255))
    body: Mapped[str] = mapped_column(Text)
    sent_at: Mapped[datetime] = _ts()


class MockTicket(Base):
    __tablename__ = "mock_tickets"
    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), index=True)
    run_id: Mapped[int | None] = mapped_column(ForeignKey("workflow_runs.id"))
    title: Mapped[str] = mapped_column(String(255))
    description: Mapped[str] = mapped_column(Text, default="")
    priority: Mapped[str] = mapped_column(String(16))
    queue: Mapped[str] = mapped_column(String(40), default="general")
    customer_email: Mapped[str | None] = mapped_column(String(254))
    status: Mapped[str] = mapped_column(String(16), default="open")
    created_at: Mapped[datetime] = _ts()


class MockCrmContact(Base):
    __tablename__ = "mock_crm_contacts"
    __table_args__ = (UniqueConstraint("organization_id", "email"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), index=True)
    email: Mapped[str] = mapped_column(String(254))
    name: Mapped[str] = mapped_column(String(120))
    company: Mapped[str] = mapped_column(String(120), default="")
    tier: Mapped[str] = mapped_column(String(16), default="standard")
    notes: Mapped[str] = mapped_column(Text, default="")
    updated_at: Mapped[datetime] = _ts()


class MockRefund(Base):
    __tablename__ = "mock_refunds"
    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), index=True)
    run_id: Mapped[int | None] = mapped_column(ForeignKey("workflow_runs.id"))
    customer_email: Mapped[str] = mapped_column(String(254))
    amount: Mapped[float] = mapped_column(Float)
    currency: Mapped[str] = mapped_column(String(3))
    reason: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = _ts()


class MockFile(Base):
    __tablename__ = "mock_files"
    __table_args__ = (UniqueConstraint("organization_id", "name"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), index=True)
    name: Mapped[str] = mapped_column(String(255))
    content: Mapped[str] = mapped_column(Text)
    deleted: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = _ts()
