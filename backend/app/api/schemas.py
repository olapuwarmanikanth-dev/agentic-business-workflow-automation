"""Request and response models for the HTTP API."""

from __future__ import annotations

from datetime import datetime
from typing import Any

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
