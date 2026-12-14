"""Run state machine (docs/workflow-model.md section 3).

Status changes go through ``transition``, a conditional UPDATE: it only succeeds if the run is
still in an allowed source state. That makes races (for example a cancel arriving while a
worker finishes a step) safe: whichever change commits first wins, the other is a no-op.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import update
from sqlalchemy.orm import Session

from app.db.models import WorkflowRun

TRANSITIONS: dict[str, frozenset[str]] = {
    "queued": frozenset({"running", "cancelled"}),
    # running -> running is a lease reclaim after a worker crash
    "running": frozenset(
        {"running", "queued", "waiting_approval", "succeeded", "failed", "dead_letter", "cancelled"}
    ),
    "waiting_approval": frozenset({"queued", "rejected", "cancelled"}),
    "succeeded": frozenset(),
    "failed": frozenset(),
    "dead_letter": frozenset(),
    "cancelled": frozenset(),
    "rejected": frozenset(),
}


def can_transition(src: str, dst: str) -> bool:
    return dst in TRANSITIONS.get(src, frozenset())


def sources_for(dst: str) -> tuple[str, ...]:
    return tuple(sorted(s for s, targets in TRANSITIONS.items() if dst in targets))


def transition(db: Session, run: WorkflowRun, dst: str, **fields: Any) -> bool:
    """Move ``run`` to ``dst`` if its *current database* state allows it. Returns success."""
    result = db.execute(
        update(WorkflowRun)
        .where(WorkflowRun.id == run.id, WorkflowRun.status.in_(sources_for(dst)))
        .values(status=dst, **fields)
        .execution_options(synchronize_session=False)
    )
    db.refresh(run)
    return bool(result.rowcount)  # type: ignore[attr-defined]
