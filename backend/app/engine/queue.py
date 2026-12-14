"""Postgres job queue: claim runs with ``FOR UPDATE SKIP LOCKED`` and a lease.

A run is claimable when it is ``queued`` and due, or ``running`` with an expired lease (its
worker died). Nothing is claimed while the global kill switch (``EXECUTION_PAUSED``) is on or
the run's organization is paused, and an organization never has more than
``max_concurrent_runs`` runs executing at once.
"""

from __future__ import annotations

import logging
import threading
from datetime import UTC, datetime, timedelta

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings
from app.db.models import Organization, WorkflowRun
from app.engine.executor import Executor
from app.llm.runner import Provider

logger = logging.getLogger(__name__)


def _now() -> datetime:
    return datetime.now(UTC)


def claim_next(db: Session) -> int | None:
    settings = get_settings()
    if settings.execution_paused:
        return None
    now = _now()
    candidates = db.scalars(
        select(WorkflowRun)
        .join(Organization, Organization.id == WorkflowRun.organization_id)
        .where(
            Organization.paused.is_(False),
            or_(
                and_(WorkflowRun.status == "queued", WorkflowRun.next_run_at <= now),
                and_(WorkflowRun.status == "running", WorkflowRun.lease_until < now),
            ),
        )
        .order_by(WorkflowRun.next_run_at, WorkflowRun.id)
        .limit(20)
        .with_for_update(skip_locked=True, of=WorkflowRun)
    ).all()
    for run in candidates:
        org = db.get(Organization, run.organization_id)
        assert org is not None
        active = db.scalar(
            select(func.count())
            .select_from(WorkflowRun)
            .where(
                WorkflowRun.organization_id == run.organization_id,
                WorkflowRun.status == "running",
                WorkflowRun.lease_until >= now,
                WorkflowRun.id != run.id,
            )
        )
        if (active or 0) >= org.max_concurrent_runs:
            continue
        run.status = "running"
        run.lease_until = now + timedelta(seconds=settings.worker_lease_seconds)
        db.commit()
        return run.id
    db.commit()  # release the row locks
    return None


def drain(
    maker: sessionmaker[Session], provider: Provider | None = None, max_runs: int = 1000
) -> int:
    """Process claimable runs until none is left. Returns how many claims were processed."""
    processed = 0
    while processed < max_runs:
        with maker() as db:
            run_id = claim_next(db)
            if run_id is None:
                return processed
            try:
                Executor(db, provider).execute(run_id)
            except Exception:
                db.rollback()
                logger.exception("executor crashed", extra={"run_id": run_id})
        processed += 1
    return processed


def run_worker(maker: sessionmaker[Session], stop: threading.Event | None = None) -> None:
    """Long-running worker loop (``python -m app.cli worker``)."""
    from app.engine.scheduler import enqueue_due_schedules

    settings = get_settings()
    stop = stop or threading.Event()
    logger.info("worker started")
    while not stop.is_set():
        try:
            with maker() as db:
                enqueue_due_schedules(db)
            busy = drain(maker, max_runs=50)
        except Exception:
            logger.exception("worker loop error")
            busy = 0
        if not busy:
            stop.wait(settings.worker_poll_seconds)
    logger.info("worker stopped")
