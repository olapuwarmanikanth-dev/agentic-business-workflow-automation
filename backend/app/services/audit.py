"""Append-only audit trail. Events are written in the caller's transaction."""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from app.core.logging import redact_value
from app.db.models import AuditEvent


def record(
    db: Session,
    organization_id: int | None,
    actor_id: int | None,
    action: str,
    entity_type: str,
    entity_id: int | str,
    details: dict[str, Any] | None = None,
) -> None:
    db.add(
        AuditEvent(
            organization_id=organization_id,
            actor_id=actor_id,
            action=action,
            entity_type=entity_type,
            entity_id=str(entity_id),
            details=redact_value(details or {}),
        )
    )
