"""Run lifecycle: create (manual, schedule, event), cancel, replay, approval decisions."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.models import (
    TERMINAL_RUN_STATUSES,
    Approval,
    ConnectorAction,
    MockInboxMessage,
    StepRun,
    Workflow,
    WorkflowRun,
    WorkflowVersion,
)
from app.engine.executor import final_step_runs, idempotency_key
from app.engine.states import transition
from app.services import audit
from app.services.workflows import WorkflowError
from app.workflows.definition import WorkflowDefinition, format_validation_error
from app.workflows.schemas import INPUT_SCHEMAS


def _now() -> datetime:
    return datetime.now(UTC)


def published_definition(db: Session, wf: Workflow) -> tuple[WorkflowVersion, WorkflowDefinition]:
    if wf.published_version_id is None:
        raise WorkflowError(409, "The workflow has no published version")
    version = db.get(WorkflowVersion, wf.published_version_id)
    assert version is not None
    return version, WorkflowDefinition.model_validate(version.definition)


def create_run(
    db: Session,
    wf: Workflow,
    payload: dict[str, Any],
    *,
    trigger_type: str,
    created_by: int | None,
    idempotency_key: str | None = None,
    mode: str = "sandbox",
) -> tuple[WorkflowRun, bool]:
    """Queue a run of the published version. Returns (run, created); a repeated idempotency key
    returns the existing run with created=False."""
    if wf.status != "active":
        raise WorkflowError(409, f"The workflow is {wf.status}; it accepts no new runs")
    version, defn = published_definition(db, wf)
    if idempotency_key:
        existing = db.scalar(
            select(WorkflowRun).where(
                WorkflowRun.workflow_id == wf.id, WorkflowRun.idempotency_key == idempotency_key
            )
        )
        if existing is not None:
            return existing, False
    try:
        data = INPUT_SCHEMAS[defn.input_schema].model_validate(payload)
    except ValidationError as exc:
        raise WorkflowError(
            422,
            f"The input does not match the {defn.input_schema!r} schema",
            format_validation_error(exc),
        ) from None
    run = WorkflowRun(
        organization_id=wf.organization_id,
        workflow_id=wf.id,
        version_id=version.id,
        status="queued",
        trigger_type=trigger_type,
        input=data.model_dump(mode="json", by_alias=True, exclude_none=True),
        idempotency_key=idempotency_key,
        mode=mode,
        created_by=created_by,
        next_run_at=_now(),
    )
    try:
        with db.begin_nested():
            db.add(run)
            db.flush()
    except IntegrityError:  # a concurrent request with the same idempotency key won
        existing = db.scalar(
            select(WorkflowRun).where(
                WorkflowRun.workflow_id == wf.id, WorkflowRun.idempotency_key == idempotency_key
            )
        )
        assert existing is not None
        return existing, False
    audit.record(
        db,
        wf.organization_id,
        created_by,
        "run.created",
        "run",
        run.id,
        {
            "workflow_id": wf.id,
            "version_no": version.version_no,
            "trigger": trigger_type,
            "mode": mode,
        },
    )
    return run, True


def cancel_run(db: Session, run: WorkflowRun, actor_id: int) -> WorkflowRun:
    if not transition(db, run, "cancelled", finished_at=_now(), lease_until=None):
        raise WorkflowError(409, f"A {run.status} run cannot be cancelled")
    for approval in db.scalars(
        select(Approval).where(Approval.run_id == run.id, Approval.status == "pending")
    ):
        approval.status = "cancelled"
        approval.decided_at = _now()
    for sr in db.scalars(
        select(StepRun).where(
            StepRun.run_id == run.id, StepRun.status.in_(("waiting_approval", "running"))
        )
    ):
        sr.status = "cancelled"
        sr.finished_at = _now()
    audit.record(db, run.organization_id, actor_id, "run.cancelled", "run", run.id, {})
    return run


def decide_approval(
    db: Session,
    approval: Approval,
    *,
    approve: bool,
    actor_id: int,
    actor_role: str,
    reason: str | None,
) -> Approval:
    if approval.status != "pending":
        raise WorkflowError(409, f"The approval is already {approval.status}")
    run = db.get(WorkflowRun, approval.run_id)
    assert run is not None
    if run.status != "waiting_approval":
        raise WorkflowError(409, f"The run is {run.status}")
    if (
        run.created_by == actor_id
        and actor_role != "admin"
        and not get_settings().allow_self_approval
    ):
        raise WorkflowError(403, "You cannot approve or reject a run you started")
    approval.decided_by = actor_id
    approval.decided_at = _now()
    approval.reason = reason
    if approve:
        approval.status = "approved"
        transition(db, run, "queued", next_run_at=_now(), error=None)
    else:
        approval.status = "rejected"
        sr = db.get(StepRun, approval.step_run_id)
        assert sr is not None
        sr.status = "rejected"
        sr.finished_at = _now()
        sr.error = f"rejected by approver: {reason}"
        transition(
            db,
            run,
            "rejected",
            finished_at=_now(),
            error_step_id=approval.step_id,
            error=f"{approval.step_id}: rejected by approver: {reason}"[:2000],
        )
    audit.record(
        db,
        run.organization_id,
        actor_id,
        "approval.approved" if approve else "approval.rejected",
        "approval",
        approval.id,
        {
            "run_id": run.id,
            "step_id": approval.step_id,
            "tool": approval.tool_name,
            "sha256": approval.payload_sha256,
            "reason": reason,
        },
    )
    return approval


def replay_run(
    db: Session, wf: Workflow, source: WorkflowRun, from_step: str | None, actor_id: int
) -> WorkflowRun:
    """New run of the same version and input that reuses the source run's verified outputs
    before ``from_step`` and executes the rest. Steps that performed a side effect are never
    executed again, so replay must start after the last one."""
    if source.status not in TERMINAL_RUN_STATUSES:
        raise WorkflowError(409, "Only a finished run can be replayed")
    if wf.status != "active":
        raise WorkflowError(409, f"The workflow is {wf.status}; it accepts no new runs")
    version = db.get(WorkflowVersion, source.version_id)
    assert version is not None
    defn = WorkflowDefinition.model_validate(version.definition)
    finals = final_step_runs(db, source.id)
    ids = [s.id for s in defn.steps]

    if from_step is None:
        from_step = next(
            (
                sid
                for sid in ids
                if finals.get(sid) is None or finals[sid].status not in ("succeeded", "skipped")
            ),
            None,
        )
        if from_step is None:
            raise WorkflowError(409, "Every step succeeded; name a from_step to replay")
    if from_step not in ids:
        raise WorkflowError(422, f"Unknown step {from_step!r}")
    start = ids.index(from_step)

    keys = [idempotency_key(source.id, sid) for sid in ids[start:]]
    executed = set(
        db.scalars(
            select(ConnectorAction.idempotency_key).where(ConnectorAction.idempotency_key.in_(keys))
        )
    )
    if executed:
        done = [sid for sid in ids[start:] if idempotency_key(source.id, sid) in executed]
        raise WorkflowError(
            409,
            f"Cannot replay from {from_step!r}: step(s) {done} already performed a side effect. "
            "Replay from a later step.",
        )
    for sid in ids[:start]:
        sr = finals.get(sid)
        if sr is None or sr.status not in ("succeeded", "skipped"):
            raise WorkflowError(409, f"Step {sid!r} before {from_step!r} did not succeed")

    run = WorkflowRun(
        organization_id=source.organization_id,
        workflow_id=source.workflow_id,
        version_id=source.version_id,
        status="queued",
        trigger_type="replay",
        input=source.input,
        mode=source.mode,
        created_by=actor_id,
        replay_of_run_id=source.id,
        replay_from_step=from_step,
        next_run_at=_now(),
    )
    db.add(run)
    db.flush()
    for pos, sid in enumerate(ids[:start]):
        old = finals[sid]
        db.add(
            StepRun(
                run_id=run.id,
                step_id=sid,
                position=pos,
                attempt=1,
                status=old.status,
                inputs=old.inputs,
                output=old.output,
                used_fallback=old.used_fallback,
                error=f"copied from run {source.id}",
                finished_at=_now(),
                duration_ms=0,
            )
        )
    audit.record(
        db,
        run.organization_id,
        actor_id,
        "run.replayed",
        "run",
        run.id,
        {"source_run_id": source.id, "from_step": from_step},
    )
    return run


def receive_email(
    db: Session,
    org_id: int,
    from_addr: str,
    to_addr: str,
    subject: str,
    body: str,
    actor_id: int | None,
) -> tuple[MockInboxMessage, list[WorkflowRun]]:
    """Deliver a message to the mock inbox and start every workflow triggered by
    ``email.received`` (one run per workflow, keyed by the message id)."""
    msg = MockInboxMessage(
        organization_id=org_id, from_addr=from_addr, to_addr=to_addr, subject=subject, body=body
    )
    db.add(msg)
    db.flush()
    runs: list[WorkflowRun] = []
    workflows = db.scalars(
        select(Workflow).where(
            Workflow.organization_id == org_id,
            Workflow.status == "active",
            Workflow.published_version_id.is_not(None),
        )
    )
    for wf in workflows:
        _, defn = published_definition(db, wf)
        if defn.trigger.type != "event":
            continue
        run, _created = create_run(
            db,
            wf,
            {"from": from_addr, "subject": subject, "body": body, "message_id": msg.id},
            trigger_type="event",
            created_by=actor_id,
            idempotency_key=f"email:{msg.id}",
        )
        runs.append(run)
    audit.record(
        db,
        org_id,
        actor_id,
        "email.received",
        "mock_inbox",
        msg.id,
        {"runs": [r.id for r in runs]},
    )
    return msg, runs
