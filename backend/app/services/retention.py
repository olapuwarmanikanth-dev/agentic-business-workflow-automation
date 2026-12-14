"""Data retention: scrub the content of old, finished runs; keep metadata.

After ``RETENTION_DAYS`` the run input, step inputs and outputs, approval payloads and evidence,
connector ledger request/result bodies and sandbox email bodies and file contents are replaced by a
marker. Statuses, timings, token counts, payload hashes and audit events stay, so dashboards,
exactly-once guarantees and the audit trail keep working.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.db.models import (
    TERMINAL_RUN_STATUSES,
    Approval,
    ConnectorAction,
    MockFile,
    MockInboxMessage,
    MockOutboxEmail,
    StepRun,
    WorkflowRun,
)
from app.services import audit

PURGED: dict[str, Any] = {"_purged": True}
PURGED_TEXT = "[purged]"


@dataclass
class PurgeReport:
    cutoff: str
    runs: int = 0
    step_runs: int = 0
    approvals: int = 0
    connector_actions: int = 0
    inbox: int = 0
    outbox: int = 0
    files: int = 0


def purge(db: Session, days: int, *, dry_run: bool = False) -> PurgeReport:
    cutoff = datetime.now(UTC) - timedelta(days=days)
    report = PurgeReport(cutoff=cutoff.isoformat())
    run_ids = list(
        db.scalars(
            select(WorkflowRun.id).where(
                WorkflowRun.status.in_(TERMINAL_RUN_STATUSES),
                WorkflowRun.created_at < cutoff,
                WorkflowRun.input != PURGED,
            )
        )
    )
    report.runs = len(run_ids)
    if run_ids:
        report.step_runs = _count(db, StepRun, StepRun.run_id.in_(run_ids))
        report.approvals = _count(db, Approval, Approval.run_id.in_(run_ids))
        # Ledger keys look like run:<id>:step:<step_id>.
        ledger_filter = ConnectorAction.idempotency_key.startswith("run:") & func.split_part(
            ConnectorAction.idempotency_key, ":", 2
        ).in_([str(rid) for rid in run_ids])
        report.connector_actions = _count(db, ConnectorAction, ledger_filter)
    old_inbox = MockInboxMessage.received_at < cutoff
    old_outbox = MockOutboxEmail.sent_at < cutoff
    old_files = (MockFile.created_at < cutoff) & (MockFile.content != PURGED_TEXT)
    report.inbox = _count(db, MockInboxMessage, old_inbox & (MockInboxMessage.body != PURGED_TEXT))
    report.outbox = _count(db, MockOutboxEmail, old_outbox & (MockOutboxEmail.body != PURGED_TEXT))
    report.files = _count(db, MockFile, old_files)
    if dry_run:
        return report

    if run_ids:
        db.execute(update(WorkflowRun).where(WorkflowRun.id.in_(run_ids)).values(input=PURGED))
        db.execute(
            update(StepRun).where(StepRun.run_id.in_(run_ids)).values(inputs=None, output=None)
        )
        db.execute(
            update(Approval)
            .where(Approval.run_id.in_(run_ids))
            .values(payload=PURGED, evidence=PURGED)
        )
        db.execute(
            update(ConnectorAction).where(ledger_filter).values(request=PURGED, result=PURGED)
        )
    db.execute(update(MockInboxMessage).where(old_inbox).values(body=PURGED_TEXT))
    db.execute(update(MockOutboxEmail).where(old_outbox).values(body=PURGED_TEXT))
    db.execute(update(MockFile).where(old_files).values(content=PURGED_TEXT))
    audit.record(db, None, None, "retention.purged", "system", "retention", asdict(report))
    db.commit()
    return report


def _count(db: Session, model: Any, where: Any) -> int:
    return int(db.scalar(select(func.count()).select_from(model).where(where)) or 0)
