"""Organization controls (kill switch, integration modes) and the mock email inbox."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy import select

from app.api.deps import (
    RUN_ROLES,
    Admin,
    CurrentTenant,
    DbSession,
    Tenant,
    not_found,
    require_roles,
)
from app.api.schemas import (
    InboundEmailIn,
    InboundEmailOut,
    IntegrationModeIn,
    IntegrationOut,
    LlmStatusOut,
    OrgStatusOut,
)
from app.core.config import get_settings
from app.db.models import CredentialMetadata, IntegrationAccount
from app.services import audit
from app.services import runs as run_svc

router = APIRouter(prefix="/api/v1", tags=["admin"])
Runner = Annotated[Tenant, Depends(require_roles(*RUN_ROLES))]


def _org_out(tenant: Tenant) -> OrgStatusOut:
    o = tenant.org
    return OrgStatusOut(
        organization_id=o.id,
        name=o.name,
        paused=o.paused,
        execution_paused_globally=get_settings().execution_paused,
        allowed_scopes=list(o.allowed_scopes or []),
        max_concurrent_runs=o.max_concurrent_runs,
        daily_token_budget=o.daily_token_budget,
        daily_cost_budget_usd=o.daily_cost_budget_usd,
    )


@router.get("/org", response_model=OrgStatusOut)
def org_status(tenant: CurrentTenant) -> OrgStatusOut:
    return _org_out(tenant)


@router.post("/org/pause", response_model=OrgStatusOut)
def pause_org(tenant: Admin, db: DbSession) -> OrgStatusOut:
    """Kill switch for this organization: workers claim none of its runs until resumed."""
    tenant.org.paused = True
    audit.record(db, tenant.org_id, tenant.user_id, "org.paused", "organization", tenant.org_id)
    db.commit()
    return _org_out(tenant)


@router.post("/org/resume", response_model=OrgStatusOut)
def resume_org(tenant: Admin, db: DbSession) -> OrgStatusOut:
    tenant.org.paused = False
    audit.record(db, tenant.org_id, tenant.user_id, "org.resumed", "organization", tenant.org_id)
    db.commit()
    return _org_out(tenant)


def _integration_out(db: DbSession, a: IntegrationAccount) -> IntegrationOut:
    creds = db.scalars(
        select(CredentialMetadata).where(CredentialMetadata.integration_account_id == a.id)
    )
    return IntegrationOut(
        id=a.id,
        connector=a.connector,
        name=a.name,
        mode=a.mode,
        # metadata only: the env var's name, never its value
        credentials=[
            {"name": c.name, "env_var": c.env_var, "last_rotated_at": c.last_rotated_at}
            for c in creds
        ],
    )


@router.get("/llm", response_model=LlmStatusOut)
def llm_status(_: CurrentTenant) -> LlmStatusOut:
    """Which provider runs agent tasks. Never returns the key itself."""
    s = get_settings()
    anthropic = s.llm_provider == "anthropic"
    return LlmStatusOut(
        provider=s.llm_provider,
        model=s.anthropic_model if anthropic else "deterministic-v1",
        api_key_configured=s.anthropic_api_key is not None,
        deterministic_fallbacks=True,
        logs_prompt_content=s.llm_log_content,
    )


@router.get("/integrations", response_model=list[IntegrationOut])
def list_integrations(tenant: CurrentTenant, db: DbSession) -> list[IntegrationOut]:
    rows = db.scalars(
        select(IntegrationAccount)
        .where(IntegrationAccount.organization_id == tenant.org_id)
        .order_by(IntegrationAccount.id)
    )
    return [_integration_out(db, a) for a in rows]


@router.patch("/integrations/{integration_id}", response_model=IntegrationOut)
def set_integration_mode(
    integration_id: int, body: IntegrationModeIn, tenant: Admin, db: DbSession
) -> IntegrationOut:
    a = db.scalar(
        select(IntegrationAccount).where(
            IntegrationAccount.id == integration_id,
            IntegrationAccount.organization_id == tenant.org_id,
        )
    )
    if a is None:
        raise not_found("Integration")
    previous = a.mode
    a.mode = body.mode
    audit.record(
        db,
        tenant.org_id,
        tenant.user_id,
        "integration.mode_changed",
        "integration",
        a.id,
        {"connector": a.connector, "from": previous, "to": body.mode},
    )
    db.commit()
    return _integration_out(db, a)


@router.post("/sandbox/inbox", response_model=InboundEmailOut, status_code=201)
def deliver_email(body: InboundEmailIn, tenant: Runner, db: DbSession) -> InboundEmailOut:
    """Simulate an inbound email: it lands in the mock inbox and starts every workflow with an
    ``email.received`` trigger."""
    msg, runs = run_svc.receive_email(
        db, tenant.org_id, body.from_, body.to, body.subject, body.body, tenant.user_id
    )
    db.commit()
    return InboundEmailOut(message_id=msg.id, run_ids=[r.id for r in runs])
