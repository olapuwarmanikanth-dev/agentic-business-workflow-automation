"""Workflow definition model, reference syntax and publish-time validation.

Two levels of checking:

* ``WorkflowDefinition`` (Pydantic): structure. Runs on every draft save. Unique step ids,
  syntactically valid references that point only at *earlier* steps, task/schema/fallback
  consistency, known input schema, trigger/input pairing.
* ``validate_for_publish``: semantics. Runs before a version can be published. Tools exist,
  every scope is declared and allowed by the organization, literal tool arguments match the
  tool's schema, references name real fields, limits are within the organization's caps.

There is no expression language: a value is either a JSON literal or a ``$.`` reference.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from app.tools.registry import SCOPES, TOOLS
from app.workflows.schemas import INPUT_SCHEMAS, OUTPUT_SCHEMAS, TASKS, schema_fields

STEP_ID = r"^[a-z][a-z0-9_]{0,39}$"
_SEG = r"[A-Za-z_][A-Za-z0-9_]*"
REF_RE = re.compile(
    rf"^\$\.(?:trigger(?:\.{_SEG})*|steps\.([a-z][a-z0-9_]{{0,39}})\.output(?:\.{_SEG})*)$"
)


@dataclass(frozen=True)
class Ref:
    source: Literal["trigger", "step"]
    step_id: str | None
    path: tuple[str, ...]


def parse_ref(value: str) -> Ref:
    """Parse ``$.trigger.a.b`` or ``$.steps.<id>.output.a.b``. Raises ValueError if invalid."""
    if not REF_RE.match(value):
        raise ValueError(
            f"invalid reference {value!r}: "
            "use $.trigger.<field> or $.steps.<step_id>.output.<field>"
        )
    parts = value.split(".")[1:]
    if parts[0] == "trigger":
        return Ref("trigger", None, tuple(parts[1:]))
    return Ref("step", parts[1], tuple(parts[3:]))


def is_ref(value: Any) -> bool:
    return isinstance(value, str) and value.startswith("$.")


def iter_refs(value: Any, where: str) -> list[tuple[str, str]]:
    """All (location, reference) pairs inside a JSON value, recursing into lists and objects."""
    if is_ref(value):
        return [(where, value)]
    found: list[tuple[str, str]] = []
    if isinstance(value, dict):
        for k, v in value.items():
            found += iter_refs(v, f"{where}.{k}")
    elif isinstance(value, list):
        for i, v in enumerate(value):
            found += iter_refs(v, f"{where}[{i}]")
    return found


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ManualTrigger(_Model):
    type: Literal["manual"]


class WebhookTrigger(_Model):
    type: Literal["webhook"]


class ScheduleTrigger(_Model):
    type: Literal["schedule"]
    every_minutes: int = Field(ge=5, le=10_080)


class EventTrigger(_Model):
    type: Literal["event"]
    event: Literal["email.received"]


Trigger = Annotated[
    ManualTrigger | WebhookTrigger | ScheduleTrigger | EventTrigger, Field(discriminator="type")
]


class Limits(_Model):
    max_run_seconds: int = Field(default=300, ge=1, le=3600)
    max_llm_calls: int = Field(default=10, ge=0, le=50)
    max_tokens: int = Field(default=50_000, ge=0, le=500_000)
    max_cost_usd: float = Field(default=1.0, ge=0, le=25)


class Retry(_Model):
    max_attempts: int = Field(default=3, ge=1, le=5)
    backoff_seconds: float = Field(default=2, ge=0, le=300)


class Condition(_Model):
    path: str
    op: Literal["eq", "ne", "in", "not_in", "gte", "lte", "exists"]
    value: Any = None

    @model_validator(mode="after")
    def _check(self) -> Condition:
        parse_ref(self.path)
        if self.op in ("in", "not_in") and not isinstance(self.value, list):
            raise ValueError(f"'{self.op}' needs a list value")
        if self.op in ("gte", "lte") and (
            isinstance(self.value, bool) or not isinstance(self.value, int | float)
        ):
            raise ValueError(f"'{self.op}' needs a number value")
        if self.op == "exists" and self.value is not None:
            raise ValueError("'exists' takes no value")
        if iter_refs(self.value, "value"):
            raise ValueError("a condition value must be a literal, not a reference")
        return self


class _Step(_Model):
    id: str = Field(pattern=STEP_ID)
    name: str | None = Field(default=None, max_length=120)
    when: Condition | None = None
    retry: Retry = Field(default_factory=Retry)
    timeout_seconds: int = Field(default=30, ge=1, le=300)
    owner: str | None = Field(default=None, max_length=80)


class AgentStep(_Step):
    kind: Literal["agent"]
    task: str
    output_schema: str
    inputs: dict[str, Any] = Field(default_factory=dict, max_length=20)
    fallback: str | None = None

    @model_validator(mode="after")
    def _check(self) -> AgentStep:
        spec = TASKS.get(self.task)
        if spec is None:
            raise ValueError(f"unknown agent task {self.task!r}; choose one of {sorted(TASKS)}")
        if self.output_schema != spec.output_schema:
            raise ValueError(
                f"task {self.task!r} produces {spec.output_schema!r}, not {self.output_schema!r}"
            )
        if self.fallback is not None and self.fallback not in spec.fallbacks:
            raise ValueError(f"fallback {self.fallback!r} is not valid for task {self.task!r}")
        return self

    @property
    def requires_approval(self) -> bool:
        return False


class ToolStep(_Step):
    kind: Literal["tool"]
    tool: str = Field(min_length=1, max_length=80)
    # Only for a tool chosen by a `recommend` step: the whitelist it must fall into.
    allowed_tools: list[str] = Field(default_factory=list, max_length=10)
    args: dict[str, Any] | str = Field(default_factory=dict)

    @model_validator(mode="after")
    def _check(self) -> ToolStep:
        if is_ref(self.tool):
            ref = parse_ref(self.tool)
            if ref.source != "step" or ref.path != ("tool",):
                raise ValueError("a dynamic tool must be $.steps.<recommend_step>.output.tool")
            if not self.allowed_tools:
                raise ValueError("a dynamic tool needs a non-empty allowed_tools whitelist")
        elif self.allowed_tools:
            raise ValueError("allowed_tools is only used with a dynamic ($.steps...) tool")
        if isinstance(self.args, str):
            ref = parse_ref(self.args)
            if ref.source != "step" or ref.path != ("args",):
                raise ValueError("args given as a reference must be $.steps.<id>.output.args")
        return self

    @property
    def is_dynamic(self) -> bool:
        return is_ref(self.tool)

    @property
    def candidate_tools(self) -> list[str]:
        return list(self.allowed_tools) if self.is_dynamic else [self.tool]

    @property
    def requires_approval(self) -> bool:
        """Derived: true if any tool this step may call has a side effect. Not configurable."""
        return any(t in TOOLS and TOOLS[t].side_effect for t in self.candidate_tools)


Step = Annotated[AgentStep | ToolStep, Field(discriminator="kind")]


class WorkflowDefinition(_Model):
    schema_version: Literal["1.0"] = "1.0"
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=1000)
    trigger: Trigger
    input_schema: str
    permissions: list[str] = Field(default_factory=list, max_length=len(SCOPES))
    limits: Limits = Field(default_factory=Limits)
    steps: list[Step] = Field(min_length=1, max_length=25)

    @model_validator(mode="after")
    def _check(self) -> WorkflowDefinition:
        if self.input_schema not in INPUT_SCHEMAS:
            raise ValueError(
                f"unknown input_schema {self.input_schema!r}; choose one of {sorted(INPUT_SCHEMAS)}"
            )
        if self.trigger.type == "schedule" and self.input_schema != "none":
            raise ValueError("a scheduled workflow takes no payload: use input_schema 'none'")
        if self.trigger.type == "event" and self.input_schema != "email_message":
            raise ValueError("the email.received event delivers an 'email_message' payload")
        unknown = [p for p in self.permissions if p not in SCOPES]
        if unknown:
            raise ValueError(f"unknown permission scopes: {unknown}")
        if len(set(self.permissions)) != len(self.permissions):
            raise ValueError("permissions contain duplicates")

        seen: dict[str, Step] = {}
        for i, step in enumerate(self.steps):
            if step.id in seen:
                raise ValueError(f"steps[{i}]: duplicate step id {step.id!r}")
            for where, raw in _step_refs(step):
                ref = parse_ref(raw)
                if ref.source == "step" and ref.step_id not in seen:
                    raise ValueError(
                        f"steps[{i}] ({step.id}) {where}: {raw!r} must reference an earlier step"
                    )
            seen[step.id] = step
        return self

    def step(self, step_id: str) -> Step | None:
        return next((s for s in self.steps if s.id == step_id), None)


def _step_refs(step: Step) -> list[tuple[str, str]]:
    refs: list[tuple[str, str]] = []
    if step.when is not None:
        refs.append(("when.path", step.when.path))
    if isinstance(step, AgentStep):
        refs += iter_refs(step.inputs, "inputs")
    else:
        if step.is_dynamic:
            refs.append(("tool", step.tool))
        refs += iter_refs(step.args, "args")
    return refs


# ------------------------------------------------------------------------- publish checks


@dataclass(frozen=True)
class OrgCaps:
    allowed_scopes: frozenset[str]
    daily_token_budget: int
    daily_cost_budget_usd: float


def validate_for_publish(defn: WorkflowDefinition, caps: OrgCaps) -> list[str]:
    """Return human-readable problems; an empty list means the version can be published."""
    errors: list[str] = []
    perms = set(defn.permissions)

    outside_org = sorted(perms - caps.allowed_scopes)
    if outside_org:
        errors.append(f"permissions {outside_org} are not allowed for this organization")
    if defn.limits.max_tokens > caps.daily_token_budget:
        errors.append(
            f"limits.max_tokens {defn.limits.max_tokens} exceeds the organization's daily "
            f"token budget {caps.daily_token_budget}"
        )
    if defn.limits.max_cost_usd > caps.daily_cost_budget_usd:
        errors.append(
            f"limits.max_cost_usd {defn.limits.max_cost_usd} exceeds the organization's daily "
            f"cost budget {caps.daily_cost_budget_usd}"
        )
    agent_steps = [s for s in defn.steps if isinstance(s, AgentStep)]
    if len(agent_steps) > defn.limits.max_llm_calls:
        errors.append(
            f"{len(agent_steps)} agent steps need at least that many LLM calls, "
            f"but limits.max_llm_calls is {defn.limits.max_llm_calls}"
        )

    trigger_fields = schema_fields(INPUT_SCHEMAS[defn.input_schema])
    for i, step in enumerate(defn.steps):
        label = f"steps[{i}] ({step.id})"
        for where, raw in _step_refs(step):
            ref = parse_ref(raw)
            if ref.source == "trigger":
                if ref.path and ref.path[0] not in trigger_fields:
                    errors.append(
                        f"{label} {where}: {raw!r}: '{ref.path[0]}' is not a field of "
                        f"input schema {defn.input_schema!r}"
                    )
            else:
                target = defn.step(ref.step_id or "")
                if isinstance(target, AgentStep):
                    fields = schema_fields(OUTPUT_SCHEMAS[target.output_schema])
                    if ref.path and ref.path[0] not in fields:
                        errors.append(
                            f"{label} {where}: {raw!r}: '{ref.path[0]}' is not a field of "
                            f"{target.output_schema!r}"
                        )
                elif isinstance(target, ToolStep) and ref.path and not target.is_dynamic:
                    spec = TOOLS.get(target.tool)
                    if spec and ref.path[0] not in spec.output_fields:
                        errors.append(
                            f"{label} {where}: {raw!r}: tool {target.tool!r} outputs "
                            f"{list(spec.output_fields)}"
                        )
        if isinstance(step, ToolStep):
            errors += _check_tool_step(defn, step, label, perms)
    return errors


def _check_tool_step(
    defn: WorkflowDefinition, step: ToolStep, label: str, perms: set[str]
) -> list[str]:
    errors: list[str] = []
    if step.is_dynamic:
        ref = parse_ref(step.tool)
        source = defn.step(ref.step_id or "")
        if not (isinstance(source, AgentStep) and source.task == "recommend"):
            errors.append(f"{label}: a dynamic tool must come from a 'recommend' agent step")
    for name in step.candidate_tools:
        spec = TOOLS.get(name)
        if spec is None:
            errors.append(f"{label}: unknown tool {name!r}")
            continue
        if spec.scope not in perms:
            errors.append(
                f"{label}: tool {name!r} needs scope {spec.scope!r}, "
                "which is not in the workflow's permissions"
            )
        if isinstance(step.args, dict) and not step.is_dynamic:
            errors += [f"{label} args: {e}" for e in _check_args(spec.args_model, step.args)]
    return errors


def _check_args(model: type[BaseModel], args: dict[str, Any]) -> list[str]:
    """Validate literal arguments now; referenced ones can only be checked at run time."""
    errors: list[str] = []
    known = set(model.model_fields)
    for key in args:
        if key not in known:
            errors.append(f"unknown argument {key!r}; expected some of {sorted(known)}")
    missing = [n for n, f in model.model_fields.items() if f.is_required() and n not in args]
    if missing:
        errors.append(f"missing required arguments {missing}")
    literal = {k: v for k, v in args.items() if k in known and not iter_refs(v, k)}
    try:
        model.model_validate(literal)
    except ValidationError as exc:
        for err in exc.errors():
            field = str(err["loc"][0]) if err["loc"] else ""
            if field in literal:
                errors.append(f"{field}: {err['msg']}")
    return errors


def canonical_json(definition: dict[str, Any]) -> str:
    return json.dumps(definition, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def definition_sha256(definition: dict[str, Any]) -> str:
    return hashlib.sha256(canonical_json(definition).encode()).hexdigest()


def format_validation_error(exc: ValidationError) -> list[str]:
    """Pydantic errors as short 'location: message' strings for API responses and the UI."""
    out = []
    for err in exc.errors():
        loc = ".".join(str(p) for p in err["loc"])
        msg = str(err["msg"]).removeprefix("Value error, ")
        out.append(f"{loc}: {msg}" if loc else msg)
    return out
