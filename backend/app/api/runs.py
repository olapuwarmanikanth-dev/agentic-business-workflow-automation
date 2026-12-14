"""Runs (trigger, list, detail, cancel, replay) and approvals (queue, approve, reject).

Everything is scoped to the caller's organization: another organization's runs and approvals
are 404. Editors and admins start, cancel and replay runs; approvers and admins decide
approvals, and nobody but an admin decides on a run they started (unless configured).
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response, status
from sqlalchemy import func, select

from app.api.deps import (
    APPROVE_ROLES,
    RUN_ROLES,
    CurrentTenant,
    DbSession,
    PageParams,
    Tenant,
    not_found,
    require_roles,
)
from app.api.schemas import (
    ApprovalOut,
    DecisionIn,
    RejectIn,
    ReplayIn,
    RunCreateIn,
    RunDetailOut,
    RunOut,
    RunPageOut,
    StepRunOut,
)
from app.db.models import (
    APPROVAL_STATUSES,
    RUN_STATUSES,
    Approval,
    AuditEvent,
    StepRun,
    Workflow,
    WorkflowRun,
    WorkflowVersion,
)
from app.services import runs as run_svc
from app.services import workflows as wf_svc

router = APIRouter(prefix="/api/v1", tags=["runs"])
Runner = Annotated[Tenant, Depends(require_roles(*RUN_ROLES))]
Approver = Annotated[Tenant, Depends(require_roles(*APPROVE_ROLES))]


def _error(exc: wf_svc.WorkflowError) -> HTTPException:
    detail: str | dict[str, object] = (
        {"message": exc.message, "errors": exc.errors} if exc.errors else exc.message
    )
    return HTTPException(status_code=exc.status_code, detail=detail)


def _run(db: DbSession, tenant: Tenant, run_id: int) -> WorkflowRun:
    run = db.scalar(
        select(WorkflowRun).where(
            WorkflowRun.id == run_id, WorkflowRun.organization_id == tenant.org_id
        )
    )
    if run is None:
        raise not_found("Run")
    return run


def _run_out(db: DbSession, run: WorkflowRun) -> RunOut:
    wf = db.get(Workflow, run.workflow_id)
    version = db.get(WorkflowVersion, run.version_id)
    assert wf is not None and version is not None
    return RunOut(
        id=run.id,
        workflow_id=run.workflow_id,
        workflow_name=wf.name,
        version_no=version.version_no,
        status=run.status,
        trigger_type=run.trigger_type,
        mode=run.mode,
        idempotency_key=run.idempotency_key,
        error=run.error,
        error_step_id=run.error_step_id,
        llm_calls=run.llm_calls,
        tokens_used=run.tokens_used,
        cost_usd=run.cost_usd,
        created_by=run.created_by,
        replay_of_run_id=run.replay_of_run_id,
        replay_from_step=run.replay_from_step,
        created_at=run.created_at,
        started_at=run.started_at,
        finished_at=run.finished_at,
    )


def _approval_out(db: DbSession, a: Approval) -> ApprovalOut:
    run = db.get(WorkflowRun, a.run_id)
    assert run is not None
    wf = db.get(Workflow, run.workflow_id)
    assert wf is not None
    return ApprovalOut(
        id=a.id,
        run_id=a.run_id,
        workflow_id=wf.id,
        workflow_name=wf.name,
        step_id=a.step_id,
        tool_name=a.tool_name,
        target=a.target,
        payload=a.payload,
        payload_sha256=a.payload_sha256,
        evidence=a.evidence,
        status=a.status,
        requested_at=a.requested_at,
        decided_by=a.decided_by,
        decided_at=a.decided_at,
        reason=a.reason,
    )


def _detail(db: DbSession, run: WorkflowRun) -> RunDetailOut:
    steps = db.scalars(
        select(StepRun).where(StepRun.run_id == run.id).order_by(StepRun.position, StepRun.attempt)
    )
    approvals = db.scalars(select(Approval).where(Approval.run_id == run.id).order_by(Approval.id))
    return RunDetailOut(
        **_run_out(db, run).model_dump(),
        input=run.input,
        steps=[StepRunOut.model_validate(s, from_attributes=True) for s in steps],
        approvals=[_approval_out(db, a) for a in approvals],
    )


# -------------------------------------------------------------------------------------- runs


@router.post("/workflows/{workflow_id}/runs", response_model=RunDetailOut, status_code=201)
def start_run(
    workflow_id: int,
    body: RunCreateIn,
    tenant: Runner,
    db: DbSession,
    response: Response,
    idempotency_key: Annotated[str | None, Header(max_length=120)] = None,
) -> RunDetailOut:
    """Manual trigger. With an ``Idempotency-Key`` header a retried request returns the
    existing run (200) instead of starting a second one."""
    wf = wf_svc.get_workflow(db, tenant, workflow_id)
    if wf is None:
        raise not_found("Workflow")
    try:
        run, created = run_svc.create_run(
            db,
            wf,
            body.input,
            trigger_type="manual",
            created_by=tenant.user_id,
            idempotency_key=idempotency_key,
            mode="dry_run" if body.dry_run else "sandbox",
        )
    except wf_svc.WorkflowError as exc:
        raise _error(exc) from None
    db.commit()
    if not created:
        response.status_code = status.HTTP_200_OK
    return _detail(db, run)


@router.get("/runs", response_model=RunPageOut)
def list_runs(
    tenant: CurrentTenant,
    db: DbSession,
    page: PageParams,
    workflow_id: int | None = None,
    run_status: Annotated[str | None, Query(alias="status")] = None,
) -> RunPageOut:
    if run_status is not None and run_status not in RUN_STATUSES:
        raise HTTPException(status_code=422, detail=f"status must be one of {list(RUN_STATUSES)}")
    q = select(WorkflowRun).where(WorkflowRun.organization_id == tenant.org_id)
    if workflow_id is not None:
        q = q.where(WorkflowRun.workflow_id == workflow_id)
    if run_status is not None:
        q = q.where(WorkflowRun.status == run_status)
    total = db.scalar(select(func.count()).select_from(q.subquery())) or 0
    rows = db.scalars(q.order_by(WorkflowRun.id.desc()).offset(page.offset).limit(page.page_size))
    return RunPageOut(
        items=[_run_out(db, r) for r in rows],
        total=total,
        page=page.page,
        page_size=page.page_size,
    )


@router.get("/runs/{run_id}", response_model=RunDetailOut)
def get_run(run_id: int, tenant: CurrentTenant, db: DbSession) -> RunDetailOut:
    return _detail(db, _run(db, tenant, run_id))


@router.get("/runs/{run_id}/report")
def run_report(run_id: int, tenant: CurrentTenant, db: DbSession) -> Response:
    """Downloadable JSON report: run, definition hash, every step attempt, approvals with
    payload hashes and decisions, and the run's audit events."""
    run = _run(db, tenant, run_id)
    version = db.get(WorkflowVersion, run.version_id)
    assert version is not None
    events = db.scalars(
        select(AuditEvent)
        .where(
            AuditEvent.organization_id == tenant.org_id,
            AuditEvent.entity_type == "run",
            AuditEvent.entity_id == str(run.id),
        )
        .order_by(AuditEvent.id)
    )
    report = {
        "report_version": 1,
        "generated_at": datetime.now(UTC).isoformat(),
        "definition_sha256": version.definition_sha256,
        "run": _detail(db, run).model_dump(mode="json"),
        "audit_events": [
            {
                "created_at": e.created_at.isoformat(),
                "actor_id": e.actor_id,
                "action": e.action,
                "details": e.details,
            }
            for e in events
        ],
    }
    return Response(
        content=json.dumps(report, indent=2, ensure_ascii=False),
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="run-{run.id}-report.json"'},
    )


@router.post("/runs/{run_id}/cancel", response_model=RunDetailOut)
def cancel_run(run_id: int, tenant: Runner, db: DbSession) -> RunDetailOut:
    run = _run(db, tenant, run_id)
    try:
        run_svc.cancel_run(db, run, tenant.user_id)
    except wf_svc.WorkflowError as exc:
        raise _error(exc) from None
    db.commit()
    return _detail(db, run)


@router.post("/runs/{run_id}/replay", response_model=RunDetailOut, status_code=201)
def replay_run(run_id: int, body: ReplayIn, tenant: Runner, db: DbSession) -> RunDetailOut:
    source = _run(db, tenant, run_id)
    wf = db.get(Workflow, source.workflow_id)
    assert wf is not None
    try:
        run = run_svc.replay_run(db, wf, source, body.from_step, tenant.user_id)
    except wf_svc.WorkflowError as exc:
        raise _error(exc) from None
    db.commit()
    return _detail(db, run)


# --------------------------------------------------------------------------------- approvals


def _approval(db: DbSession, tenant: Tenant, approval_id: int) -> Approval:
    a = db.scalar(
        select(Approval).where(
            Approval.id == approval_id, Approval.organization_id == tenant.org_id
        )
    )
    if a is None:
        raise not_found("Approval")
    return a


@router.get("/approvals", response_model=list[ApprovalOut])
def list_approvals(
    tenant: CurrentTenant,
    db: DbSession,
    approval_status: Annotated[str, Query(alias="status")] = "pending",
) -> list[ApprovalOut]:
    if approval_status not in APPROVAL_STATUSES:
        raise HTTPException(
            status_code=422, detail=f"status must be one of {list(APPROVAL_STATUSES)}"
        )
    rows = db.scalars(
        select(Approval)
        .where(Approval.organization_id == tenant.org_id, Approval.status == approval_status)
        .order_by(Approval.id.desc())
        .limit(200)
    )
    return [_approval_out(db, a) for a in rows]


@router.get("/approvals/{approval_id}", response_model=ApprovalOut)
def get_approval(approval_id: int, tenant: CurrentTenant, db: DbSession) -> ApprovalOut:
    return _approval_out(db, _approval(db, tenant, approval_id))


def _decide(
    db: DbSession, tenant: Tenant, approval_id: int, approve: bool, reason: str | None
) -> ApprovalOut:
    a = _approval(db, tenant, approval_id)
    try:
        run_svc.decide_approval(
            db, a, approve=approve, actor_id=tenant.user_id, actor_role=tenant.role, reason=reason
        )
    except wf_svc.WorkflowError as exc:
        raise _error(exc) from None
    db.commit()
    return _approval_out(db, a)


@router.post("/approvals/{approval_id}/approve", response_model=ApprovalOut)
def approve(approval_id: int, body: DecisionIn, tenant: Approver, db: DbSession) -> ApprovalOut:
    return _decide(db, tenant, approval_id, True, body.reason)


@router.post("/approvals/{approval_id}/reject", response_model=ApprovalOut)
def reject(approval_id: int, body: RejectIn, tenant: Approver, db: DbSession) -> ApprovalOut:
    return _decide(db, tenant, approval_id, False, body.reason)
