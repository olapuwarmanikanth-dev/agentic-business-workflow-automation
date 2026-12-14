"""Workflow lifecycle: create, version, edit drafts, validate, publish, clone, pause/resume.

Rules:
* Versions are numbered per workflow. Only a ``draft`` can be edited; published and retired
  versions are immutable (their SHA-256 is recorded).
* At most one draft exists at a time, and exactly zero or one version is ``published``.
  Publishing retires the previous published version. A retired version can be published again
  (rollback), after passing the same checks.
* Every change writes an audit event in the same transaction.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from pydantic import ValidationError
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import Tenant
from app.db.models import Workflow, WorkflowStep, WorkflowVersion
from app.services import audit
from app.workflows.definition import (
    AgentStep,
    OrgCaps,
    WorkflowDefinition,
    definition_sha256,
    format_validation_error,
    validate_for_publish,
)


class WorkflowError(Exception):
    def __init__(self, status_code: int, message: str, errors: list[str] | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message
        self.errors = errors or []


def parse_definition(raw: dict[str, Any]) -> WorkflowDefinition:
    try:
        return WorkflowDefinition.model_validate(raw)
    except ValidationError as exc:
        raise WorkflowError(
            422, "The workflow definition is invalid", format_validation_error(exc)
        ) from None


def org_caps(tenant: Tenant) -> OrgCaps:
    org = tenant.org
    return OrgCaps(
        allowed_scopes=frozenset(org.allowed_scopes or []),
        daily_token_budget=org.daily_token_budget,
        daily_cost_budget_usd=org.daily_cost_budget_usd,
    )


def check_definition(tenant: Tenant, raw: dict[str, Any]) -> list[str]:
    """All problems that would block publishing, structural and semantic."""
    try:
        defn = WorkflowDefinition.model_validate(raw)
    except ValidationError as exc:
        return format_validation_error(exc)
    return validate_for_publish(defn, org_caps(tenant))


def _now() -> datetime:
    return datetime.now(UTC)


def _normalised(defn: WorkflowDefinition) -> dict[str, Any]:
    # Stored as validated, with defaults filled in, so every version is explicit.
    return defn.model_dump(mode="json", exclude_none=True)


def _materialise_steps(db: Session, version: WorkflowVersion, defn: WorkflowDefinition) -> None:
    db.execute(delete(WorkflowStep).where(WorkflowStep.version_id == version.id))
    for pos, step in enumerate(defn.steps):
        db.add(
            WorkflowStep(
                version_id=version.id,
                position=pos,
                step_id=step.id,
                kind=step.kind,
                tool_name=None if isinstance(step, AgentStep) else step.tool,
                task=step.task if isinstance(step, AgentStep) else None,
                requires_approval=step.requires_approval,
            )
        )


def _new_version(
    db: Session, tenant: Tenant, wf: Workflow, defn: WorkflowDefinition, version_no: int
) -> WorkflowVersion:
    data = _normalised(defn)
    version = WorkflowVersion(
        workflow_id=wf.id,
        version_no=version_no,
        state="draft",
        definition=data,
        definition_sha256=definition_sha256(data),
        created_by=tenant.user_id,
    )
    db.add(version)
    db.flush()
    _materialise_steps(db, version, defn)
    return version


def get_workflow(db: Session, tenant: Tenant, workflow_id: int) -> Workflow | None:
    return db.scalar(
        select(Workflow).where(
            Workflow.id == workflow_id, Workflow.organization_id == tenant.org_id
        )
    )


def get_version(db: Session, wf: Workflow, version_no: int) -> WorkflowVersion | None:
    return db.scalar(
        select(WorkflowVersion).where(
            WorkflowVersion.workflow_id == wf.id, WorkflowVersion.version_no == version_no
        )
    )


def latest_version_no(db: Session, wf: Workflow) -> int:
    n = db.scalar(
        select(func.max(WorkflowVersion.version_no)).where(WorkflowVersion.workflow_id == wf.id)
    )
    return int(n or 0)


def create_workflow(
    db: Session,
    tenant: Tenant,
    key: str,
    name: str,
    description: str,
    raw_definition: dict[str, Any],
    template: str | None = None,
) -> Workflow:
    defn = parse_definition(raw_definition)
    exists = db.scalar(
        select(Workflow.id).where(Workflow.organization_id == tenant.org_id, Workflow.key == key)
    )
    if exists is not None:
        raise WorkflowError(409, f"A workflow with key {key!r} already exists")
    wf = Workflow(
        organization_id=tenant.org_id,
        key=key,
        name=name,
        description=description,
        template=template,
        status="active",
        created_by=tenant.user_id,
    )
    db.add(wf)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise WorkflowError(409, f"A workflow with key {key!r} already exists") from None
    version = _new_version(db, tenant, wf, defn, 1)
    audit.record(
        db,
        tenant.org_id,
        tenant.user_id,
        "workflow.created",
        "workflow",
        wf.id,
        {"key": key, "template": template, "version_no": version.version_no},
    )
    return wf


def add_draft(
    db: Session, tenant: Tenant, wf: Workflow, raw_definition: dict[str, Any]
) -> WorkflowVersion:
    defn = parse_definition(raw_definition)
    draft = db.scalar(
        select(WorkflowVersion).where(
            WorkflowVersion.workflow_id == wf.id, WorkflowVersion.state == "draft"
        )
    )
    if draft is not None:
        raise WorkflowError(
            409, f"Version {draft.version_no} is already a draft: edit it or publish it first"
        )
    version = _new_version(db, tenant, wf, defn, latest_version_no(db, wf) + 1)
    wf.updated_at = _now()
    audit.record(
        db,
        tenant.org_id,
        tenant.user_id,
        "workflow.version_created",
        "workflow",
        wf.id,
        {"version_no": version.version_no},
    )
    return version


def update_draft(
    db: Session,
    tenant: Tenant,
    wf: Workflow,
    version: WorkflowVersion,
    raw_definition: dict[str, Any],
) -> WorkflowVersion:
    if version.state != "draft":
        raise WorkflowError(
            409, f"Version {version.version_no} is {version.state} and cannot be edited"
        )
    defn = parse_definition(raw_definition)
    data = _normalised(defn)
    version.definition = data
    version.definition_sha256 = definition_sha256(data)
    _materialise_steps(db, version, defn)
    wf.updated_at = _now()
    audit.record(
        db,
        tenant.org_id,
        tenant.user_id,
        "workflow.draft_updated",
        "workflow",
        wf.id,
        {"version_no": version.version_no, "sha256": version.definition_sha256},
    )
    return version


def publish(db: Session, tenant: Tenant, wf: Workflow, version: WorkflowVersion) -> WorkflowVersion:
    if version.state == "published":
        raise WorkflowError(409, f"Version {version.version_no} is already published")
    if wf.status == "archived":
        raise WorkflowError(409, "An archived workflow cannot be published")
    errors = check_definition(tenant, version.definition)
    if errors:
        raise WorkflowError(422, "The version cannot be published", errors)
    current = db.get(WorkflowVersion, wf.published_version_id) if wf.published_version_id else None
    if current is not None:
        current.state = "retired"
    version.state = "published"
    version.published_by = tenant.user_id
    version.published_at = _now()
    wf.published_version_id = version.id
    wf.updated_at = _now()
    audit.record(
        db,
        tenant.org_id,
        tenant.user_id,
        "workflow.published",
        "workflow",
        wf.id,
        {
            "version_no": version.version_no,
            "sha256": version.definition_sha256,
            "retired_version_no": current.version_no if current else None,
        },
    )
    return version


def clone(
    db: Session, tenant: Tenant, wf: Workflow, key: str, name: str, version_no: int | None
) -> Workflow:
    number = version_no or latest_version_no(db, wf)
    source = get_version(db, wf, number)
    if source is None:
        raise WorkflowError(404, f"Version {number} not found")
    definition = dict(source.definition)
    definition["name"] = name
    copy = create_workflow(db, tenant, key, name, wf.description, definition, wf.template)
    audit.record(
        db,
        tenant.org_id,
        tenant.user_id,
        "workflow.cloned",
        "workflow",
        copy.id,
        {"source_workflow_id": wf.id, "source_version_no": number},
    )
    return copy


_TRANSITIONS = {
    "pause": ({"active"}, "paused"),
    "resume": ({"paused"}, "active"),
    "archive": ({"active", "paused"}, "archived"),
}


def change_status(db: Session, tenant: Tenant, wf: Workflow, action: str) -> Workflow:
    allowed_from, target = _TRANSITIONS[action]
    if wf.status not in allowed_from:
        raise WorkflowError(409, f"Cannot {action} a workflow that is {wf.status}")
    previous = wf.status
    wf.status = target
    wf.updated_at = _now()
    audit.record(
        db,
        tenant.org_id,
        tenant.user_id,
        f"workflow.{action}d" if action != "pause" else "workflow.paused",
        "workflow",
        wf.id,
        {"from": previous, "to": target},
    )
    return wf
