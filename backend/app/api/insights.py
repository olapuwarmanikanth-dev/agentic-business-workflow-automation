"""Read-only views for the UI: dashboard metrics, audit log, mock connector sandbox."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel
from sqlalchemy import func, select

from app.api.deps import Admin, CurrentTenant, DbSession, PageParams
from app.core.config import get_settings
from app.db.models import (
    Approval,
    AuditEvent,
    MockCrmContact,
    MockFile,
    MockInboxMessage,
    MockOutboxEmail,
    MockRefund,
    MockTicket,
    UsageRecord,
    User,
    Workflow,
    WorkflowRun,
)

router = APIRouter(prefix="/api/v1", tags=["insights"])

FINISHED = ("succeeded", "failed", "dead_letter", "cancelled", "rejected")


class DashboardOut(BaseModel):
    days: int
    active_workflows: int
    paused_workflows: int
    runs_total: int
    runs_by_status: dict[str, int]
    success_rate: float | None
    failure_rate: float | None
    approvals_waiting: int
    avg_duration_seconds: float | None
    llm_calls: int
    tokens: int
    cost_usd: float | None
    fallback_rate: float | None
    provider: str


@router.get("/dashboard", response_model=DashboardOut)
def dashboard(
    tenant: CurrentTenant, db: DbSession, days: Annotated[int, Query(ge=1, le=90)] = 7
) -> DashboardOut:
    org = tenant.org_id
    since = datetime.now(UTC) - timedelta(days=days)
    wf_counts = dict(
        db.execute(
            select(Workflow.status, func.count())
            .where(Workflow.organization_id == org)
            .group_by(Workflow.status)
        ).all()
    )
    by_status = dict(
        db.execute(
            select(WorkflowRun.status, func.count())
            .where(WorkflowRun.organization_id == org, WorkflowRun.created_at >= since)
            .group_by(WorkflowRun.status)
        ).all()
    )
    finished = sum(by_status.get(s, 0) for s in FINISHED)
    avg = db.scalar(
        select(
            func.avg(func.extract("epoch", WorkflowRun.finished_at - WorkflowRun.started_at))
        ).where(
            WorkflowRun.organization_id == org,
            WorkflowRun.created_at >= since,
            WorkflowRun.status == "succeeded",
            WorkflowRun.started_at.is_not(None),
        )
    )
    usage = db.execute(
        select(
            func.count(),
            func.coalesce(func.sum(UsageRecord.input_tokens + UsageRecord.output_tokens), 0),
            func.sum(UsageRecord.cost_usd),
            func.count().filter(UsageRecord.used_fallback.is_(True)),
        ).where(UsageRecord.organization_id == org, UsageRecord.created_at >= since)
    ).one()
    calls, tokens, cost, fallbacks = int(usage[0]), int(usage[1]), usage[2], int(usage[3])
    waiting = db.scalar(
        select(func.count())
        .select_from(Approval)
        .where(Approval.organization_id == org, Approval.status == "pending")
    )
    return DashboardOut(
        days=days,
        active_workflows=int(wf_counts.get("active", 0)),
        paused_workflows=int(wf_counts.get("paused", 0)),
        runs_total=int(sum(by_status.values())),
        runs_by_status={k: int(v) for k, v in by_status.items()},
        success_rate=round(by_status.get("succeeded", 0) / finished, 3) if finished else None,
        failure_rate=(
            round((by_status.get("failed", 0) + by_status.get("dead_letter", 0)) / finished, 3)
            if finished
            else None
        ),
        approvals_waiting=int(waiting or 0),
        avg_duration_seconds=round(float(avg), 2) if avg is not None else None,
        llm_calls=calls,
        tokens=tokens,
        cost_usd=round(float(cost), 6) if cost is not None else None,
        fallback_rate=round(fallbacks / calls, 3) if calls else None,
        provider=get_settings().llm_provider,
    )


class AuditOut(BaseModel):
    id: int
    created_at: datetime
    actor_email: str | None
    action: str
    entity_type: str
    entity_id: str
    details: dict[str, Any]


class AuditPageOut(BaseModel):
    items: list[AuditOut]
    total: int
    page: int
    page_size: int


@router.get("/audit", response_model=AuditPageOut)
def audit_log(
    tenant: Admin,
    db: DbSession,
    page: PageParams,
    action: Annotated[str | None, Query(max_length=64)] = None,
    entity_type: Annotated[str | None, Query(max_length=32)] = None,
) -> AuditPageOut:
    """Audit events of the caller's organization (admins only), newest first."""
    q = (
        select(AuditEvent, User.email)
        .outerjoin(User, User.id == AuditEvent.actor_id)
        .where(AuditEvent.organization_id == tenant.org_id)
    )
    if action:
        q = q.where(AuditEvent.action.startswith(action))
    if entity_type:
        q = q.where(AuditEvent.entity_type == entity_type)
    total = db.scalar(select(func.count()).select_from(q.subquery())) or 0
    rows = db.execute(
        q.order_by(AuditEvent.id.desc()).offset(page.offset).limit(page.page_size)
    ).all()
    return AuditPageOut(
        items=[
            AuditOut(
                id=e.id,
                created_at=e.created_at,
                actor_email=email,
                action=e.action,
                entity_type=e.entity_type,
                entity_id=e.entity_id,
                details=e.details,
            )
            for e, email in rows
        ],
        total=total,
        page=page.page,
        page_size=page.page_size,
    )


SandboxKind = Literal["inbox", "outbox", "tickets", "crm", "refunds", "files"]
_SANDBOX: dict[str, tuple[Any, list[str]]] = {
    "inbox": (MockInboxMessage, ["id", "from_addr", "to_addr", "subject", "body", "received_at"]),
    "outbox": (MockOutboxEmail, ["id", "run_id", "to_addr", "subject", "body", "sent_at"]),
    "tickets": (
        MockTicket,
        ["id", "run_id", "title", "priority", "queue", "status", "customer_email", "created_at"],
    ),
    "crm": (MockCrmContact, ["id", "email", "name", "company", "tier", "notes", "updated_at"]),
    "refunds": (
        MockRefund,
        ["id", "run_id", "customer_email", "amount", "currency", "reason", "created_at"],
    ),
    "files": (MockFile, ["id", "name", "content", "deleted", "created_at"]),
}


@router.get("/sandbox/{kind}")
def sandbox(kind: SandboxKind, tenant: CurrentTenant, db: DbSession) -> list[dict[str, Any]]:
    """The latest 100 rows of a mock connector table (synthetic sandbox data only)."""
    model, columns = _SANDBOX[kind]
    rows = db.scalars(
        select(model)
        .where(model.organization_id == tenant.org_id)
        .order_by(model.id.desc())
        .limit(100)
    )
    return [{c: getattr(r, c) for c in columns} for r in rows]
