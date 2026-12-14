"""Named data schemas used by workflow definitions.

* Input schemas validate trigger payloads before a run is created.
* Task output schemas validate every agent step's output (LLM or fallback) before it is stored.

Both are referenced from definitions by name, so a definition can never smuggle in its own schema.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

EmailStr = Field(min_length=3, max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


# ---------------------------------------------------------------- trigger input schemas


class NoInput(_Strict):
    """For scheduled workflows: the payload must be empty."""


class EmailMessage(_Strict):
    from_: str = Field(alias="from", min_length=3, max_length=254, pattern=r"^[^@\s]+@[^@\s]+$")
    subject: str = Field(min_length=1, max_length=300)
    body: str = Field(min_length=1, max_length=20_000)
    message_id: int | None = Field(default=None, ge=1)

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, populate_by_name=True)


class InvoiceDocument(_Strict):
    document_name: str = Field(min_length=1, max_length=255)
    content: str = Field(min_length=1, max_length=50_000)
    submitted_by: str | None = EmailStr


class SupportTicket(_Strict):
    customer_email: str = EmailStr
    subject: str = Field(min_length=1, max_length=300)
    description: str = Field(min_length=1, max_length=20_000)
    plan: Literal["free", "pro", "enterprise"] = "free"


class LeadForm(_Strict):
    name: str = Field(min_length=1, max_length=120)
    email: str = EmailStr
    company: str = Field(default="", max_length=120)
    employees: int = Field(default=0, ge=0, le=1_000_000)
    message: str = Field(default="", max_length=5000)


class RefundRequest(_Strict):
    customer_email: str = EmailStr
    order_id: str = Field(min_length=1, max_length=40, pattern=r"^[A-Za-z0-9\-_]+$")
    amount: float = Field(gt=0, le=10_000)
    currency: Literal["USD", "EUR", "GBP", "INR"]
    reason: str = Field(min_length=3, max_length=2000)


INPUT_SCHEMAS: dict[str, type[_Strict]] = {
    "none": NoInput,
    "email_message": EmailMessage,
    "invoice_document": InvoiceDocument,
    "support_ticket": SupportTicket,
    "lead_form": LeadForm,
    "refund_request": RefundRequest,
}


# ---------------------------------------------------------------- agent task output schemas

Category = Literal["billing", "refund", "technical", "account", "sales", "spam", "other"]
Priority = Literal["low", "normal", "high", "urgent"]


class EmailTriage(_Strict):
    category: Category
    priority: Priority
    summary: str = Field(min_length=3, max_length=200)
    sentiment: Literal["negative", "neutral", "positive"]
    confidence: float = Field(ge=0, le=1)


class InvoiceFields(_Strict):
    vendor: str = Field(min_length=1, max_length=120)
    invoice_number: str = Field(min_length=1, max_length=60)
    invoice_date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    due_date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    total: float = Field(ge=0, le=10_000_000)
    currency: Literal["USD", "EUR", "GBP", "INR"]
    confidence: float = Field(ge=0, le=1)


class ReplyDraft(_Strict):
    subject: str = Field(min_length=1, max_length=200)
    body: str = Field(min_length=1, max_length=5000)
    tone: Literal["formal", "friendly", "apologetic"]


class LeadScore(_Strict):
    score: int = Field(ge=0, le=100)
    tier: Literal["standard", "priority", "enterprise"]
    reasons: list[str] = Field(min_length=1, max_length=5)


class NextAction(_Strict):
    """A proposal only. It is executed by a later tool step that whitelists the tool."""

    tool: str | None = Field(default=None, max_length=60)
    args: dict[str, Any] = Field(default_factory=dict)
    rationale: str = Field(min_length=3, max_length=500)
    confidence: float = Field(ge=0, le=1)


class TaskSpec(BaseModel):
    output_schema: str
    fallbacks: tuple[str, ...]


OUTPUT_SCHEMAS: dict[str, type[_Strict]] = {
    "email_triage": EmailTriage,
    "invoice_fields": InvoiceFields,
    "reply_draft": ReplyDraft,
    "lead_score": LeadScore,
    "next_action": NextAction,
}

# Each agent task has exactly one output schema and a set of deterministic fallbacks.
TASKS: dict[str, TaskSpec] = {
    "classify": TaskSpec(output_schema="email_triage", fallbacks=("keyword_email_classifier",)),
    "extract": TaskSpec(output_schema="invoice_fields", fallbacks=("regex_invoice_parser",)),
    "draft": TaskSpec(output_schema="reply_draft", fallbacks=("template_reply",)),
    "score": TaskSpec(output_schema="lead_score", fallbacks=("rule_lead_scorer",)),
    "recommend": TaskSpec(output_schema="next_action", fallbacks=("rule_next_action",)),
}


def schema_fields(model: type[BaseModel]) -> set[str]:
    """Top-level field names as they appear in JSON (aliases included)."""
    return {(f.alias or name) for name, f in model.model_fields.items()}
