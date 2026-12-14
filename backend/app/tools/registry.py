"""Tool registry: the only actions a workflow can take.

There is deliberately no shell, SQL, URL-fetch or code-execution tool. Every tool has a strict
argument schema (extra fields forbidden), a permission scope, a timeout and a side-effect flag.
Side-effect tools always require human approval (see docs/security.md).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

SCOPES: dict[str, bool] = {  # scope -> has side effects
    "compute": False,
    "read:email": False,
    "read:crm": False,
    "read:files": False,
    "read:tickets": False,
    "write:ticket": True,
    "send:email": True,
    "write:crm": True,
    "issue:refund": True,
    "write:files": True,
    "delete:files": True,
}

Email = Field(min_length=3, max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
Priority = Literal["low", "normal", "high", "urgent"]


class _Args(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class RenderTemplateArgs(_Args):
    template: str = Field(min_length=1, max_length=4000)
    values: dict[str, str | int | float | None] = Field(default_factory=dict, max_length=30)


class ReadMessageArgs(_Args):
    message_id: int = Field(ge=1)


class SendEmailArgs(_Args):
    to: str = Email
    subject: str = Field(min_length=1, max_length=200)
    body: str = Field(min_length=1, max_length=5000)


class FindContactArgs(_Args):
    email: str = Email


class UpdateContactArgs(_Args):
    email: str = Email
    tier: Literal["standard", "priority", "enterprise"] | None = None
    notes_append: str | None = Field(default=None, max_length=1000)


class IssueRefundArgs(_Args):
    customer_email: str = Email
    amount: float = Field(gt=0, le=10_000)
    currency: Literal["USD", "EUR", "GBP", "INR"]
    reason: str = Field(min_length=3, max_length=500)


class CreateTicketArgs(_Args):
    title: str = Field(min_length=3, max_length=200)
    description: str = Field(default="", max_length=5000)
    priority: Priority = "normal"
    queue: Literal["billing", "technical", "account", "general"] = "general"
    customer_email: str | None = Field(
        default=None, min_length=3, max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$"
    )


class UpdateTicketArgs(_Args):
    ticket_id: int = Field(ge=1)
    priority: Priority | None = None
    status: Literal["open", "pending", "resolved"] | None = None


class WeeklyStatsArgs(_Args):
    days: int = Field(default=7, ge=1, le=31)


class ReadDocumentArgs(_Args):
    name: str = Field(min_length=1, max_length=255)


class StoreDocumentArgs(_Args):
    name: str = Field(min_length=1, max_length=255, pattern=r"^[\w\-. ]+$")
    content: str = Field(max_length=20_000)


class DeleteDocumentArgs(_Args):
    name: str = Field(min_length=1, max_length=255)


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    scope: str
    args_model: type[_Args]
    output_fields: tuple[str, ...]
    target_field: str | None = None  # which argument names the "exact target" shown to approvers
    timeout_seconds: int = 10

    @property
    def side_effect(self) -> bool:
        return SCOPES[self.scope]

    @property
    def connector(self) -> str:
        return self.name.split(".", 1)[0]

    def json_schema(self) -> dict[str, Any]:
        return self.args_model.model_json_schema()


TOOLS: dict[str, ToolSpec] = {
    t.name: t
    for t in (
        ToolSpec(
            "compute.render_template",
            "Fill a $placeholder text template with values (no code execution).",
            "compute",
            RenderTemplateArgs,
            ("text",),
        ),
        ToolSpec(
            "email.read_message",
            "Read one message from the mock inbox.",
            "read:email",
            ReadMessageArgs,
            ("from", "subject", "body"),
        ),
        ToolSpec(
            "email.send",
            "Send an email from the shared mailbox (mock outbox).",
            "send:email",
            SendEmailArgs,
            ("message_id",),
            target_field="to",
        ),
        ToolSpec(
            "crm.find_contact",
            "Look up a CRM contact by email.",
            "read:crm",
            FindContactArgs,
            ("found", "name", "company", "tier"),
        ),
        ToolSpec(
            "crm.update_contact",
            "Change a CRM contact's tier or append a note.",
            "write:crm",
            UpdateContactArgs,
            ("contact_id",),
            target_field="email",
        ),
        ToolSpec(
            "crm.issue_refund",
            "Issue a refund to a customer (mock payments).",
            "issue:refund",
            IssueRefundArgs,
            ("refund_id",),
            target_field="customer_email",
        ),
        ToolSpec(
            "ticketing.create_ticket",
            "Open a ticket in the helpdesk queue.",
            "write:ticket",
            CreateTicketArgs,
            ("ticket_id",),
            target_field="queue",
        ),
        ToolSpec(
            "ticketing.update_ticket",
            "Change a ticket's priority or status.",
            "write:ticket",
            UpdateTicketArgs,
            ("ticket_id",),
            target_field="ticket_id",
        ),
        ToolSpec(
            "ticketing.weekly_stats",
            "Count helpdesk tickets opened in the last N days, by priority, queue and status.",
            "read:tickets",
            WeeklyStatsArgs,
            ("days", "opened", "by_priority", "by_queue", "by_status"),
        ),
        ToolSpec(
            "files.read_document",
            "Read a document from file storage.",
            "read:files",
            ReadDocumentArgs,
            ("name", "content"),
        ),
        ToolSpec(
            "files.store_document",
            "Store a document in file storage.",
            "write:files",
            StoreDocumentArgs,
            ("file_id",),
            target_field="name",
        ),
        ToolSpec(
            "files.delete_document",
            "Delete a document from file storage.",
            "delete:files",
            DeleteDocumentArgs,
            ("deleted",),
            target_field="name",
        ),
    )
}


def get_tool(name: str) -> ToolSpec | None:
    return TOOLS.get(name)
