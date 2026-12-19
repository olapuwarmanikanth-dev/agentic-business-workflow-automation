"""Request and response models for the HTTP API."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


# ------------------------------------------------------------------------------------- auth


class LoginIn(_In):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=256)
    organization_id: int | None = None


class SwitchOrgIn(_In):
    organization_id: int


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"  # noqa: S105 - OAuth2 token type, not a secret
    expires_in: int
    organization_id: int
    role: str


class OrgMembershipOut(BaseModel):
    organization_id: int
    organization_name: str
    role: str


class MeOut(BaseModel):
    id: int
    email: str
    full_name: str
    organization_id: int
    organization_name: str
    role: str
    memberships: list[OrgMembershipOut]
    is_guest: bool = False


# -------------------------------------------------------------------------------- workflows

KEY_PATTERN = r"^[a-z][a-z0-9-]{1,59}$"


class WorkflowCreateIn(_In):
    key: str = Field(pattern=KEY_PATTERN)
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=1000)
    definition: dict[str, Any]


class WorkflowUpdateIn(_In):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=1000)


class DefinitionIn(_In):
    definition: dict[str, Any]


class CloneIn(_In):
    key: str = Field(pattern=KEY_PATTERN)
    name: str = Field(min_length=1, max_length=120)
    version_no: int | None = Field(default=None, ge=1)


class VersionSummaryOut(BaseModel):
    version_no: int
    state: str
    definition_sha256: str
    created_at: datetime
    published_at: datetime | None


class StepOut(BaseModel):
    position: int
    step_id: str
    kind: str
    tool_name: str | None
    task: str | None
    requires_approval: bool


class VersionOut(VersionSummaryOut):
    workflow_id: int
    definition: dict[str, Any]
    steps: list[StepOut]


class WorkflowOut(BaseModel):
    id: int
    key: str
    name: str
    description: str
    template: str | None
    status: str
    published_version_no: int | None
    latest_version_no: int
    created_at: datetime
    updated_at: datetime


class WorkflowDetailOut(WorkflowOut):
    versions: list[VersionSummaryOut]


class ValidationOut(BaseModel):
    valid: bool
    errors: list[str]


class ToolOut(BaseModel):
    name: str
    description: str
    scope: str
    side_effect: bool
    requires_approval: bool
    timeout_seconds: int
    input_schema: dict[str, Any]
    output_fields: list[str]


# ------------------------------------------------------------------------------------- runs


class RunCreateIn(_In):
    input: dict[str, Any] = Field(default_factory=dict)
    dry_run: bool = False


class ReplayIn(_In):
    from_step: str | None = Field(default=None, max_length=60)


class StepRunOut(BaseModel):
    id: int
    step_id: str
    position: int
    attempt: int
    status: str
    inputs: dict[str, Any] | None
    output: dict[str, Any] | None
    error: str | None
    error_kind: str | None
    used_fallback: bool
    started_at: datetime
    finished_at: datetime | None
    duration_ms: int | None


class ApprovalOut(BaseModel):
    id: int
    run_id: int
    workflow_id: int
    workflow_name: str
    step_id: str
    tool_name: str
    target: str
    payload: dict[str, Any]
    payload_sha256: str
    evidence: dict[str, Any]
    status: str
    requested_at: datetime
    decided_by: int | None
    decided_at: datetime | None
    reason: str | None


class RunOut(BaseModel):
    id: int
    workflow_id: int
    workflow_name: str
    version_no: int
    status: str
    trigger_type: str
    mode: str
    idempotency_key: str | None
    error: str | None
    error_step_id: str | None
    llm_calls: int
    tokens_used: int
    cost_usd: float
    created_by: int | None
    replay_of_run_id: int | None
    replay_from_step: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class RunDetailOut(RunOut):
    input: dict[str, Any]
    steps: list[StepRunOut]
    approvals: list[ApprovalOut]


class RunPageOut(BaseModel):
    items: list[RunOut]
    total: int
    page: int
    page_size: int


class DecisionIn(_In):
    reason: str | None = Field(default=None, max_length=1000)


class RejectIn(_In):
    reason: str = Field(min_length=3, max_length=1000)


# -------------------------------------------------------------------------------- templates


class TemplateSummaryOut(BaseModel):
    key: str
    name: str
    description: str
    trigger: dict[str, Any]
    input_schema: str
    steps: list[dict[str, Any]]
    sample_input: dict[str, Any]


class TemplateOut(TemplateSummaryOut):
    definition: dict[str, Any]
    expected: dict[str, Any] | None


class InstantiateIn(_In):
    key: str | None = Field(default=None, pattern=KEY_PATTERN)
    name: str | None = Field(default=None, min_length=1, max_length=120)
    publish: bool = True


# ---------------------------------------------------------------------------- admin/sandbox


class IntegrationOut(BaseModel):
    id: int
    connector: str
    name: str
    mode: str
    credentials: list[dict[str, Any]]


class IntegrationModeIn(_In):
    mode: Literal["dry_run", "sandbox"]


class OrgStatusOut(BaseModel):
    organization_id: int
    name: str
    paused: bool
    execution_paused_globally: bool
    allowed_scopes: list[str]
    max_concurrent_runs: int
    daily_token_budget: int
    daily_cost_budget_usd: float


class InboundEmailIn(_In):
    from_: str = Field(alias="from", min_length=3, max_length=254, pattern=r"^[^@\s]+@[^@\s]+$")
    to: str = Field(default="support@northwind.example", max_length=254)
    subject: str = Field(min_length=1, max_length=255)
    body: str = Field(min_length=1, max_length=20_000)


class InboundEmailOut(BaseModel):
    message_id: int
    run_ids: list[int]


class LlmStatusOut(BaseModel):
    provider: str
    model: str
    api_key_configured: bool
    deterministic_fallbacks: bool
    logs_prompt_content: bool
