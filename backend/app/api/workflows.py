"""Workflow definitions: CRUD, versions, validation, publish, clone, pause/resume/archive.

Reads are open to every role in the organization; changes need ``editor`` or ``admin``.
Everything is scoped to the caller's organization; other organizations' workflows are 404.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, HTTPException, Path, status
from sqlalchemy import select

from app.api.deps import CurrentTenant, DbSession, Editor, Tenant, not_found
from app.api.schemas import (
    CloneIn,
    DefinitionIn,
    StepOut,
    ValidationOut,
    VersionOut,
    VersionSummaryOut,
    WorkflowCreateIn,
    WorkflowDetailOut,
    WorkflowOut,
    WorkflowUpdateIn,
)
from app.db.models import Workflow, WorkflowStep, WorkflowVersion
from app.services import audit
from app.services import workflows as svc

router = APIRouter(prefix="/api/v1/workflows", tags=["workflows"])

VersionNo = Annotated[int, Path(ge=1)]


def _raise(exc: svc.WorkflowError) -> HTTPException:
    detail: str | dict[str, object] = (
        {"message": exc.message, "errors": exc.errors} if exc.errors else exc.message
    )
    return HTTPException(status_code=exc.status_code, detail=detail)


def _load(db: DbSession, tenant: Tenant, workflow_id: int) -> Workflow:
    wf = svc.get_workflow(db, tenant, workflow_id)
    if wf is None:
        raise not_found("Workflow")
    return wf


def _load_version(db: DbSession, wf: Workflow, version_no: int) -> WorkflowVersion:
    version = svc.get_version(db, wf, version_no)
    if version is None:
        raise not_found("Version")
    return version


def _summary(v: WorkflowVersion) -> VersionSummaryOut:
    return VersionSummaryOut(
        version_no=v.version_no,
        state=v.state,
        definition_sha256=v.definition_sha256,
        created_at=v.created_at,
        published_at=v.published_at,
    )


def _workflow_out(db: DbSession, wf: Workflow) -> WorkflowOut:
    published = (
        db.get(WorkflowVersion, wf.published_version_id) if wf.published_version_id else None
    )
    return WorkflowOut(
        id=wf.id,
        key=wf.key,
        name=wf.name,
        description=wf.description,
        template=wf.template,
        status=wf.status,
        published_version_no=published.version_no if published else None,
        latest_version_no=svc.latest_version_no(db, wf),
        created_at=wf.created_at,
        updated_at=wf.updated_at,
    )


def _detail(db: DbSession, wf: Workflow) -> WorkflowDetailOut:
    versions = db.scalars(
        select(WorkflowVersion)
        .where(WorkflowVersion.workflow_id == wf.id)
        .order_by(WorkflowVersion.version_no.desc())
    )
    return WorkflowDetailOut(
        **_workflow_out(db, wf).model_dump(), versions=[_summary(v) for v in versions]
    )


def _version_out(db: DbSession, v: WorkflowVersion) -> VersionOut:
    steps = db.scalars(
        select(WorkflowStep).where(WorkflowStep.version_id == v.id).order_by(WorkflowStep.position)
    )
    return VersionOut(
        **_summary(v).model_dump(),
        workflow_id=v.workflow_id,
        definition=v.definition,
        steps=[
            StepOut(
                position=s.position,
                step_id=s.step_id,
                kind=s.kind,
                tool_name=s.tool_name,
                task=s.task,
                requires_approval=s.requires_approval,
            )
            for s in steps
        ],
    )


@router.get("", response_model=list[WorkflowOut])
def list_workflows(
    tenant: CurrentTenant, db: DbSession, include_archived: bool = False
) -> list[WorkflowOut]:
    q = select(Workflow).where(Workflow.organization_id == tenant.org_id)
    if not include_archived:
        q = q.where(Workflow.status != "archived")
    return [_workflow_out(db, wf) for wf in db.scalars(q.order_by(Workflow.id))]


@router.post("", response_model=WorkflowDetailOut, status_code=status.HTTP_201_CREATED)
def create_workflow(body: WorkflowCreateIn, tenant: Editor, db: DbSession) -> WorkflowDetailOut:
    try:
        wf = svc.create_workflow(db, tenant, body.key, body.name, body.description, body.definition)
    except svc.WorkflowError as exc:
        raise _raise(exc) from None
    db.commit()
    return _detail(db, wf)


@router.post("/validate", response_model=ValidationOut)
def validate_definition(body: DefinitionIn, tenant: CurrentTenant) -> ValidationOut:
    """Dry check of a definition against the publish rules. Nothing is saved."""
    errors = svc.check_definition(tenant, body.definition)
    return ValidationOut(valid=not errors, errors=errors)


@router.get("/{workflow_id}", response_model=WorkflowDetailOut)
def get_workflow(workflow_id: int, tenant: CurrentTenant, db: DbSession) -> WorkflowDetailOut:
    return _detail(db, _load(db, tenant, workflow_id))


@router.patch("/{workflow_id}", response_model=WorkflowDetailOut)
def update_workflow(
    workflow_id: int, body: WorkflowUpdateIn, tenant: Editor, db: DbSession
) -> WorkflowDetailOut:
    wf = _load(db, tenant, workflow_id)
    changes = body.model_dump(exclude_none=True)
    for field, value in changes.items():
        setattr(wf, field, value)
    if changes:
        wf.updated_at = datetime.now(UTC)
        audit.record(
            db,
            tenant.org_id,
            tenant.user_id,
            "workflow.updated",
            "workflow",
            wf.id,
            {"fields": sorted(changes)},
        )
    db.commit()
    return _detail(db, wf)


def _change_status(
    db: DbSession, tenant: Tenant, workflow_id: int, action: str
) -> WorkflowDetailOut:
    wf = _load(db, tenant, workflow_id)
    try:
        svc.change_status(db, tenant, wf, action)
    except svc.WorkflowError as exc:
        raise _raise(exc) from None
    db.commit()
    return _detail(db, wf)


@router.post("/{workflow_id}/pause", response_model=WorkflowDetailOut)
def pause_workflow(workflow_id: int, tenant: Editor, db: DbSession) -> WorkflowDetailOut:
    """Paused workflows accept no new runs; runs already queued are not affected."""
    return _change_status(db, tenant, workflow_id, "pause")


@router.post("/{workflow_id}/resume", response_model=WorkflowDetailOut)
def resume_workflow(workflow_id: int, tenant: Editor, db: DbSession) -> WorkflowDetailOut:
    return _change_status(db, tenant, workflow_id, "resume")


@router.post("/{workflow_id}/archive", response_model=WorkflowDetailOut)
def archive_workflow(workflow_id: int, tenant: Editor, db: DbSession) -> WorkflowDetailOut:
    return _change_status(db, tenant, workflow_id, "archive")


@router.post("/{workflow_id}/clone", response_model=WorkflowDetailOut, status_code=201)
def clone_workflow(
    workflow_id: int, body: CloneIn, tenant: Editor, db: DbSession
) -> WorkflowDetailOut:
    wf = _load(db, tenant, workflow_id)
    try:
        copy = svc.clone(db, tenant, wf, body.key, body.name, body.version_no)
    except svc.WorkflowError as exc:
        raise _raise(exc) from None
    db.commit()
    return _detail(db, copy)


@router.get("/{workflow_id}/versions/{version_no}", response_model=VersionOut)
def get_version(
    workflow_id: int, version_no: VersionNo, tenant: CurrentTenant, db: DbSession
) -> VersionOut:
    wf = _load(db, tenant, workflow_id)
    return _version_out(db, _load_version(db, wf, version_no))


@router.post("/{workflow_id}/versions", response_model=VersionOut, status_code=201)
def add_version(workflow_id: int, body: DefinitionIn, tenant: Editor, db: DbSession) -> VersionOut:
    wf = _load(db, tenant, workflow_id)
    try:
        version = svc.add_draft(db, tenant, wf, body.definition)
    except svc.WorkflowError as exc:
        raise _raise(exc) from None
    db.commit()
    return _version_out(db, version)


@router.put("/{workflow_id}/versions/{version_no}", response_model=VersionOut)
def update_version(
    workflow_id: int, version_no: VersionNo, body: DefinitionIn, tenant: Editor, db: DbSession
) -> VersionOut:
    wf = _load(db, tenant, workflow_id)
    version = _load_version(db, wf, version_no)
    try:
        svc.update_draft(db, tenant, wf, version, body.definition)
    except svc.WorkflowError as exc:
        raise _raise(exc) from None
    db.commit()
    return _version_out(db, version)


@router.post("/{workflow_id}/versions/{version_no}/validate", response_model=ValidationOut)
def validate_version(
    workflow_id: int, version_no: VersionNo, tenant: CurrentTenant, db: DbSession
) -> ValidationOut:
    wf = _load(db, tenant, workflow_id)
    errors = svc.check_definition(tenant, _load_version(db, wf, version_no).definition)
    return ValidationOut(valid=not errors, errors=errors)


@router.post("/{workflow_id}/versions/{version_no}/publish", response_model=VersionOut)
def publish_version(
    workflow_id: int, version_no: VersionNo, tenant: Editor, db: DbSession
) -> VersionOut:
    wf = _load(db, tenant, workflow_id)
    version = _load_version(db, wf, version_no)
    try:
        svc.publish(db, tenant, wf, version)
    except svc.WorkflowError as exc:
        raise _raise(exc) from None
    db.commit()
    return _version_out(db, version)
