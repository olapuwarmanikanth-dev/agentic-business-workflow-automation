"""Schedule triggers: enqueue one run per workflow per period.

The idempotency key is the period bucket (``schedule:<n>``), so several workers ticking at the
same time still create exactly one run per period.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.models import Organization, Workflow
from app.services.runs import create_run, published_definition
from app.services.workflows import WorkflowError

logger = logging.getLogger(__name__)


def enqueue_due_schedules(db: Session, now: datetime | None = None) -> int:
    if get_settings().execution_paused:
        return 0
    now = now or datetime.now(UTC)
    created = 0
    rows = db.execute(
        select(Workflow, Organization)
        .join(Organization, Organization.id == Workflow.organization_id)
        .where(
            Workflow.status == "active",
            Workflow.published_version_id.is_not(None),
            Organization.paused.is_(False),
        )
    ).all()
    for wf, _org in rows:
        _, defn = published_definition(db, wf)
        if defn.trigger.type != "schedule":
            continue
        bucket = int(now.timestamp()) // (defn.trigger.every_minutes * 60)
        try:
            _, is_new = create_run(
                db,
                wf,
                {},
                trigger_type="schedule",
                created_by=None,
                idempotency_key=f"schedule:{bucket}",
            )
        except WorkflowError:
            logger.exception("could not enqueue scheduled run", extra={"workflow_id": wf.id})
            continue
        created += int(is_new)
    db.commit()
    return created
