"""Mock connectors: email inbox/outbox, CRM, helpdesk tickets, file storage.

Every query is filtered by the organization. Side-effect tools are exactly-once: the action and
its ``connector_actions`` ledger row (unique idempotency key) are written in the caller's
transaction, and a repeated key returns the recorded result instead of acting again.
There are no real connectors; ``live`` mode does not exist.
"""

from __future__ import annotations

import string
from collections import Counter
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import (
    ConnectorAction,
    MockCrmContact,
    MockFile,
    MockInboxMessage,
    MockOutboxEmail,
    MockRefund,
    MockTicket,
)
from app.engine.errors import PermanentError


class Ctx:
    def __init__(self, db: Session, org_id: int, run_id: int | None) -> None:
        self.db = db
        self.org_id = org_id
        self.run_id = run_id


Handler = Callable[[Ctx, dict[str, Any]], dict[str, Any]]


# ------------------------------------------------------------------------------ read tools


def render_template(ctx: Ctx, a: dict[str, Any]) -> dict[str, Any]:
    values = {k: "" if v is None else str(v) for k, v in a.get("values", {}).items()}
    return {"text": string.Template(a["template"]).safe_substitute(values)}


def read_message(ctx: Ctx, a: dict[str, Any]) -> dict[str, Any]:
    msg = ctx.db.scalar(
        select(MockInboxMessage).where(
            MockInboxMessage.id == a["message_id"], MockInboxMessage.organization_id == ctx.org_id
        )
    )
    if msg is None:
        raise PermanentError(f"no inbox message {a['message_id']}")
    return {"from": msg.from_addr, "subject": msg.subject, "body": msg.body}


def find_contact(ctx: Ctx, a: dict[str, Any]) -> dict[str, Any]:
    c = _contact(ctx, a["email"])
    if c is None:
        return {"found": False, "name": None, "company": None, "tier": None}
    return {"found": True, "name": c.name, "company": c.company, "tier": c.tier}


def read_document(ctx: Ctx, a: dict[str, Any]) -> dict[str, Any]:
    f = _file(ctx, a["name"])
    if f is None or f.deleted:
        raise PermanentError(f"no document named {a['name']!r}")
    return {"name": f.name, "content": f.content}


def weekly_stats(ctx: Ctx, a: dict[str, Any]) -> dict[str, Any]:
    days = int(a.get("days", 7))
    since = datetime.now(UTC) - timedelta(days=days)
    tickets = list(
        ctx.db.scalars(
            select(MockTicket).where(
                MockTicket.organization_id == ctx.org_id, MockTicket.created_at >= since
            )
        )
    )
    return {
        "days": days,
        "opened": len(tickets),
        "by_priority": dict(sorted(Counter(t.priority for t in tickets).items())),
        "by_queue": dict(sorted(Counter(t.queue for t in tickets).items())),
        "by_status": dict(sorted(Counter(t.status for t in tickets).items())),
    }


# ------------------------------------------------------------------------ side-effect tools


def send_email(ctx: Ctx, a: dict[str, Any]) -> dict[str, Any]:
    mail = MockOutboxEmail(
        organization_id=ctx.org_id,
        run_id=ctx.run_id,
        to_addr=a["to"],
        subject=a["subject"],
        body=a["body"],
    )
    ctx.db.add(mail)
    ctx.db.flush()
    return {"message_id": mail.id}


def update_contact(ctx: Ctx, a: dict[str, Any]) -> dict[str, Any]:
    c = _contact(ctx, a["email"])
    if c is None:
        raise PermanentError("no CRM contact with that email")
    if a.get("tier"):
        c.tier = a["tier"]
    if a.get("notes_append"):
        c.notes = (c.notes + "\n" if c.notes else "") + a["notes_append"]
    c.updated_at = datetime.now(UTC)
    return {"contact_id": c.id}


def issue_refund(ctx: Ctx, a: dict[str, Any]) -> dict[str, Any]:
    refund = MockRefund(
        organization_id=ctx.org_id,
        run_id=ctx.run_id,
        customer_email=a["customer_email"],
        amount=a["amount"],
        currency=a["currency"],
        reason=a["reason"],
    )
    ctx.db.add(refund)
    ctx.db.flush()
    return {"refund_id": refund.id}


def create_ticket(ctx: Ctx, a: dict[str, Any]) -> dict[str, Any]:
    ticket = MockTicket(
        organization_id=ctx.org_id,
        run_id=ctx.run_id,
        title=a["title"],
        description=a.get("description", ""),
        priority=a.get("priority", "normal"),
        queue=a.get("queue", "general"),
        customer_email=a.get("customer_email"),
    )
    ctx.db.add(ticket)
    ctx.db.flush()
    return {"ticket_id": ticket.id}


def update_ticket(ctx: Ctx, a: dict[str, Any]) -> dict[str, Any]:
    t = ctx.db.scalar(
        select(MockTicket).where(
            MockTicket.id == a["ticket_id"], MockTicket.organization_id == ctx.org_id
        )
    )
    if t is None:
        raise PermanentError(f"no ticket {a['ticket_id']}")
    if a.get("priority"):
        t.priority = a["priority"]
    if a.get("status"):
        t.status = a["status"]
    return {"ticket_id": t.id}


def store_document(ctx: Ctx, a: dict[str, Any]) -> dict[str, Any]:
    f = _file(ctx, a["name"])
    if f is None:
        f = MockFile(organization_id=ctx.org_id, name=a["name"], content=a["content"])
        ctx.db.add(f)
    else:
        f.content, f.deleted = a["content"], False
    ctx.db.flush()
    return {"file_id": f.id}


def delete_document(ctx: Ctx, a: dict[str, Any]) -> dict[str, Any]:
    f = _file(ctx, a["name"])
    if f is None or f.deleted:
        raise PermanentError(f"no document named {a['name']!r}")
    f.deleted = True
    return {"deleted": True}


def _contact(ctx: Ctx, email: str) -> MockCrmContact | None:
    return ctx.db.scalar(
        select(MockCrmContact).where(
            MockCrmContact.organization_id == ctx.org_id, MockCrmContact.email == email.lower()
        )
    )


def _file(ctx: Ctx, name: str) -> MockFile | None:
    return ctx.db.scalar(
        select(MockFile).where(MockFile.organization_id == ctx.org_id, MockFile.name == name)
    )


HANDLERS: dict[str, Handler] = {
    "compute.render_template": render_template,
    "email.read_message": read_message,
    "email.send": send_email,
    "crm.find_contact": find_contact,
    "crm.update_contact": update_contact,
    "crm.issue_refund": issue_refund,
    "ticketing.create_ticket": create_ticket,
    "ticketing.update_ticket": update_ticket,
    "ticketing.weekly_stats": weekly_stats,
    "files.read_document": read_document,
    "files.store_document": store_document,
    "files.delete_document": delete_document,
}


def execute_read(
    db: Session, org_id: int, run_id: int | None, tool: str, args: dict[str, Any]
) -> dict[str, Any]:
    return HANDLERS[tool](Ctx(db, org_id, run_id), args)


def execute_side_effect(
    db: Session,
    org_id: int,
    run_id: int | None,
    tool: str,
    payload: dict[str, Any],
    idempotency_key: str,
) -> dict[str, Any]:
    """Perform the action once per idempotency key. The caller commits."""
    done = db.scalar(
        select(ConnectorAction).where(ConnectorAction.idempotency_key == idempotency_key)
    )
    if done is not None:
        if done.organization_id != org_id or done.tool_name != tool:
            raise PermanentError("idempotency key already used for a different action")
        return {**done.result, "deduplicated": True}
    result = HANDLERS[tool](Ctx(db, org_id, run_id), payload)
    db.add(
        ConnectorAction(
            organization_id=org_id,
            idempotency_key=idempotency_key,
            tool_name=tool,
            request=payload,
            result=result,
        )
    )
    db.flush()  # the unique constraint fires here if another worker raced us
    return result
