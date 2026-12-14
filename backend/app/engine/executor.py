"""Execute a claimed run step by step.

Guarantees (docs/workflow-model.md section 4):

* Every attempt is a ``step_runs`` row, committed before and after the step's work.
* Steps that already succeeded (or were skipped) are never executed again; a run always resumes
  at the first unfinished step, whether after a retry, an approval or a lost worker lease.
* Side-effect tools run only in sandbox mode, only after an approval of the exact payload, and
  with the idempotency key ``run:<run_id>:step:<step_id>``.
* Cancellation, the kill switch and run limits are checked before every step.
"""

from __future__ import annotations

import logging
import time
from datetime import UTC, datetime, timedelta
from typing import Any

from pydantic import ValidationError
from sqlalchemy import func, select, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.connectors import mock
from app.core.config import get_settings
from app.db.models import (
    Approval,
    IntegrationAccount,
    Organization,
    StepRun,
    UsageRecord,
    WorkflowRun,
    WorkflowVersion,
)
from app.engine.errors import PermanentError, StepError, TransientError
from app.engine.refs import evaluate, resolve, resolve_optional
from app.engine.states import transition
from app.llm.runner import Provider, get_provider, run_agent_task
from app.services import audit
from app.tools.registry import TOOLS, ToolSpec
from app.workflows.definition import AgentStep, ToolStep, WorkflowDefinition, definition_sha256

logger = logging.getLogger(__name__)
FINISHED_STEP = ("succeeded", "skipped")


def _now() -> datetime:
    return datetime.now(UTC)


def idempotency_key(run_id: int, step_id: str) -> str:
    return f"run:{run_id}:step:{step_id}"


def final_step_runs(db: Session, run_id: int) -> dict[str, StepRun]:
    """The latest attempt of every step of a run."""
    rows = db.scalars(
        select(StepRun).where(StepRun.run_id == run_id).order_by(StepRun.step_id, StepRun.attempt)
    )
    return {r.step_id: r for r in rows}


def build_context(run: WorkflowRun, finals: dict[str, StepRun]) -> dict[str, Any]:
    return {
        "trigger": run.input,
        "steps": {
            sid: {"output": sr.output if sr.status == "succeeded" else None}
            for sid, sr in finals.items()
        },
    }


class Executor:
    def __init__(self, db: Session, provider: Provider | None = None) -> None:
        self.db = db
        self.provider = provider or get_provider()
        self.settings = get_settings()

    # ----------------------------------------------------------------------- run level

    def execute(self, run_id: int) -> None:
        db = self.db
        run = db.get(WorkflowRun, run_id)
        if run is None or run.status != "running":
            return
        version = db.get(WorkflowVersion, run.version_id)
        org = db.get(Organization, run.organization_id)
        assert version is not None and org is not None
        defn = WorkflowDefinition.model_validate(version.definition)
        if run.started_at is None:
            run.started_at = _now()
            db.commit()

        for position, step in enumerate(defn.steps):
            finals = final_step_runs(db, run.id)
            latest = finals.get(step.id)
            if latest is not None and latest.status in FINISHED_STEP:
                continue
            if not self._may_continue(run, org, defn):
                return
            ctx = build_context(run, finals)
            try:
                done = self._run_step(run, org, defn, step, position, latest, ctx)
            except StepError as exc:  # raised outside an attempt (e.g. limits)
                self._fail_run(run, step.id, exc, None)
                return
            if not done:  # waiting for approval, retry scheduled, or run ended
                return
            transition(db, run, "running", lease_until=self._lease())  # heartbeat
            db.commit()

        if transition(db, run, "succeeded", finished_at=_now(), lease_until=None, error=None):
            audit.record(db, run.organization_id, None, "run.succeeded", "run", run.id, {})
        db.commit()

    def _lease(self) -> datetime:
        return _now() + timedelta(seconds=self.settings.worker_lease_seconds)

    def _may_continue(self, run: WorkflowRun, org: Organization, defn: WorkflowDefinition) -> bool:
        db = self.db
        db.refresh(run)
        db.refresh(org)
        if run.status != "running":  # cancelled (or otherwise finished) by someone else
            return False
        if self.settings.execution_paused or org.paused:
            transition(db, run, "queued", lease_until=None, next_run_at=_now())
            db.commit()
            return False
        started = run.started_at or _now()
        if (_now() - started).total_seconds() > defn.limits.max_run_seconds:
            self._fail_run(run, None, PermanentError("run exceeded limits.max_run_seconds"), None)
            return False
        return True

    # ---------------------------------------------------------------------- step level

    def _run_step(
        self,
        run: WorkflowRun,
        org: Organization,
        defn: WorkflowDefinition,
        step: AgentStep | ToolStep,
        position: int,
        latest: StepRun | None,
        ctx: dict[str, Any],
    ) -> bool:
        db = self.db
        if latest is not None and latest.status == "waiting_approval":
            return self._resume_after_approval(run, org, step, latest)
        if latest is not None and latest.status in (
            "failed",
            "dead_letter",
            "rejected",
            "cancelled",
        ):
            return False  # the run is already finished

        attempt = 1
        if latest is not None:
            if latest.status == "running":  # the previous worker died mid-step
                latest.status = "retry_scheduled"
                latest.error = "interrupted: worker lease expired"
                latest.error_kind = "transient"
                latest.finished_at = _now()
            attempt = latest.attempt + 1
            if attempt > step.retry.max_attempts:
                self._dead_letter(run, step.id, latest)
                return False

        sr = StepRun(
            run_id=run.id, step_id=step.id, position=position, attempt=attempt, status="running"
        )
        db.add(sr)
        db.commit()
        start = time.perf_counter()
        try:
            if step.when is not None and not evaluate(step.when, ctx):
                self._finish(sr, "skipped", start, output=None)
                db.commit()
                return True
            if isinstance(step, AgentStep):
                self._agent_step(run, org, defn, step, sr, ctx, attempt)
            else:
                return self._tool_step(run, org, defn, step, sr, ctx, start)
            self._finish(sr, "succeeded", start)
            db.commit()
            return True
        except TransientError as exc:
            db.rollback()
            self._retry_or_dead_letter(run, step, sr, exc, start)
            return False
        except PermanentError as exc:
            db.rollback()
            self._fail_run(run, step.id, exc, sr, start)
            return False
        except OperationalError as exc:  # e.g. statement_timeout on a tool step
            db.rollback()
            self._retry_or_dead_letter(
                run, step, sr, TransientError(f"database error: {exc.orig}"), start
            )
            return False

    def _agent_step(
        self,
        run: WorkflowRun,
        org: Organization,
        defn: WorkflowDefinition,
        step: AgentStep,
        sr: StepRun,
        ctx: dict[str, Any],
        attempt: int,
    ) -> None:
        inputs = resolve_optional(step.inputs, ctx)
        sr.inputs = inputs
        self._check_llm_limits(run, org, defn)
        result = run_agent_task(
            self.provider,
            step.task,
            inputs,
            fallback=step.fallback,
            timeout_seconds=step.timeout_seconds,
            last_attempt=attempt >= step.retry.max_attempts,
        )
        sr.output = result.output
        sr.used_fallback = result.used_fallback
        if result.fallback_reason:
            sr.error = f"fallback used: {result.fallback_reason}"[:2000]
        cost = self._cost(result.input_tokens, result.output_tokens)
        run.llm_calls += 1 if result.provider_called else 0
        run.tokens_used += result.input_tokens + result.output_tokens
        run.cost_usd += cost or 0.0
        self.db.add(
            UsageRecord(
                organization_id=run.organization_id,
                run_id=run.id,
                step_run_id=sr.id,
                provider=result.provider,
                model=result.model,
                input_tokens=result.input_tokens,
                output_tokens=result.output_tokens,
                cost_usd=cost,
                latency_ms=result.latency_ms,
                used_fallback=result.used_fallback,
            )
        )

    def _cost(self, input_tokens: int, output_tokens: int) -> float | None:
        s = self.settings
        if s.llm_input_usd_per_mtok is None or s.llm_output_usd_per_mtok is None:
            return None
        return (
            input_tokens * s.llm_input_usd_per_mtok + output_tokens * s.llm_output_usd_per_mtok
        ) / 1_000_000

    def _check_llm_limits(
        self, run: WorkflowRun, org: Organization, defn: WorkflowDefinition
    ) -> None:
        limits = defn.limits
        if run.llm_calls >= limits.max_llm_calls:
            raise PermanentError(f"run reached limits.max_llm_calls ({limits.max_llm_calls})")
        if run.tokens_used >= limits.max_tokens:
            raise PermanentError(f"run reached limits.max_tokens ({limits.max_tokens})")
        if run.cost_usd >= limits.max_cost_usd > 0:
            raise PermanentError(f"run reached limits.max_cost_usd ({limits.max_cost_usd})")
        since = _now() - timedelta(days=1)
        tokens, cost = self.db.execute(
            select(
                func.coalesce(func.sum(UsageRecord.input_tokens + UsageRecord.output_tokens), 0),
                func.coalesce(func.sum(UsageRecord.cost_usd), 0.0),
            ).where(UsageRecord.organization_id == org.id, UsageRecord.created_at >= since)
        ).one()
        if tokens >= org.daily_token_budget:
            raise PermanentError("the organization's daily token budget is used up")
        if cost >= org.daily_cost_budget_usd:
            raise PermanentError("the organization's daily cost budget is used up")

    def _tool_step(
        self,
        run: WorkflowRun,
        org: Organization,
        defn: WorkflowDefinition,
        step: ToolStep,
        sr: StepRun,
        ctx: dict[str, Any],
        start: float,
    ) -> bool:
        db = self.db
        name = self._tool_name(step, ctx)
        if name is None:  # a recommend step proposed no action
            self._finish(sr, "skipped", start, output=None)
            sr.error = "no tool was recommended"
            db.commit()
            return True
        spec = TOOLS[name]
        self._check_scope(spec, defn, org)
        raw_args = (
            resolve(step.args, ctx, "args")
            if isinstance(step.args, str)
            else (resolve_optional(step.args, ctx))
        )
        if not isinstance(raw_args, dict):
            raise PermanentError("args must resolve to an object")
        try:
            payload = spec.args_model.model_validate(raw_args).model_dump(
                mode="json", exclude_none=True
            )
        except ValidationError as exc:
            problems = "; ".join(
                f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors()
            )
            raise PermanentError(f"invalid arguments for {name}: {problems}") from None
        sr.inputs = {"tool": name, "args": payload}

        if not spec.side_effect:
            db.execute(text(f"SET LOCAL statement_timeout = {int(step.timeout_seconds * 1000)}"))
            sr.output = mock.execute_read(db, org.id, run.id, name, payload)
            self._finish(sr, "succeeded", start)
            db.commit()
            return True

        if self._effective_mode(run, spec) == "dry_run":
            sr.output = {
                **{f: None for f in spec.output_fields},
                "dry_run": True,
                "would_execute": {"tool": name, "args": payload},
            }
            self._finish(sr, "succeeded", start)
            audit.record(
                db,
                run.organization_id,
                None,
                "action.dry_run",
                "run",
                run.id,
                {"step_id": step.id, "tool": name},
            )
            db.commit()
            return True

        # sandbox: stop here until an approver decides on this exact payload
        target = str(payload.get(spec.target_field, "")) if spec.target_field else ""
        approval = Approval(
            organization_id=run.organization_id,
            run_id=run.id,
            step_run_id=sr.id,
            step_id=step.id,
            tool_name=name,
            target=target[:255],
            payload=payload,
            payload_sha256=definition_sha256(payload),
            evidence=self._evidence(run, defn),
            status="pending",
        )
        db.add(approval)
        sr.status = "waiting_approval"
        transition(db, run, "waiting_approval", lease_until=None)
        db.flush()
        audit.record(
            db,
            run.organization_id,
            None,
            "approval.requested",
            "approval",
            approval.id,
            {"run_id": run.id, "step_id": step.id, "tool": name, "sha256": approval.payload_sha256},
        )
        db.commit()
        return False

    def _resume_after_approval(
        self, run: WorkflowRun, org: Organization, step: AgentStep | ToolStep, sr: StepRun
    ) -> bool:
        db = self.db
        # The approval belongs to the step's first waiting attempt; later attempts (transient
        # failures while executing the approved action) reuse the same decision.
        approval = db.scalar(
            select(Approval)
            .where(Approval.run_id == run.id, Approval.step_id == step.id)
            .order_by(Approval.id.desc())
            .limit(1)
        )
        if approval is None or approval.status == "pending":
            transition(db, run, "waiting_approval", lease_until=None)
            db.commit()
            return False
        if approval.status != "approved":
            return False  # rejected/cancelled runs are finished by the API
        start = time.perf_counter()
        try:
            if definition_sha256(approval.payload) != approval.payload_sha256:
                raise PermanentError("the approved payload was modified after approval")
            spec = TOOLS[approval.tool_name]
            self._check_scope_runtime(spec, org)
            db.execute(text(f"SET LOCAL statement_timeout = {int(step.timeout_seconds * 1000)}"))
            output = mock.execute_side_effect(
                db,
                org.id,
                run.id,
                approval.tool_name,
                approval.payload,
                idempotency_key(run.id, step.id),
            )
            sr.output = output
            sr.status = "succeeded"
            sr.finished_at = _now()
            sr.duration_ms = int((time.perf_counter() - start) * 1000)
            audit.record(
                db,
                run.organization_id,
                approval.decided_by,
                "action.executed",
                "run",
                run.id,
                {
                    "step_id": step.id,
                    "tool": approval.tool_name,
                    "approval_id": approval.id,
                    "result": output,
                },
            )
            db.commit()
            return True
        except PermanentError as exc:
            db.rollback()
            self._fail_run(run, step.id, exc, sr, start)
            return False
        except (TransientError, OperationalError) as exc:
            # Retry the approved action (same payload, same idempotency key) with backoff,
            # up to the step's max_attempts; then dead-letter it.
            db.rollback()
            sr = db.merge(sr)
            sr.error = str(exc)[:2000]
            sr.error_kind = "transient"
            if sr.attempt >= step.retry.max_attempts:
                self._finish(sr, "dead_letter", start)
                self._dead_letter(run, step.id, sr)
                return False
            self._finish(sr, "retry_scheduled", start)
            db.add(
                StepRun(
                    run_id=run.id,
                    step_id=step.id,
                    position=sr.position,
                    attempt=sr.attempt + 1,
                    status="waiting_approval",
                    inputs=sr.inputs,
                )
            )
            delay = min(
                self.settings.max_backoff_seconds,
                step.retry.backoff_seconds * (2 ** (sr.attempt - 1)),
            )
            transition(
                db,
                run,
                "queued",
                lease_until=None,
                next_run_at=_now() + timedelta(seconds=delay),
                error=f"{step.id} attempt {sr.attempt}: {exc}"[:2000],
            )
            db.commit()
            return False

    # ------------------------------------------------------------------------- helpers

    def _tool_name(self, step: ToolStep, ctx: dict[str, Any]) -> str | None:
        if not step.is_dynamic:
            return step.tool
        proposed = resolve_optional(step.tool, ctx)
        if proposed is None:
            return None
        if proposed not in step.allowed_tools:
            raise PermanentError(f"tool not allowed: {proposed!r} is not in allowed_tools")
        return str(proposed)

    def _check_scope(self, spec: ToolSpec, defn: WorkflowDefinition, org: Organization) -> None:
        if spec.scope not in defn.permissions:
            raise PermanentError(
                f"permission denied: {spec.scope} is not in the workflow's permissions"
            )
        self._check_scope_runtime(spec, org)

    def _check_scope_runtime(self, spec: ToolSpec, org: Organization) -> None:
        if spec.scope not in (org.allowed_scopes or []):
            raise PermanentError(
                f"permission denied: {spec.scope} is not allowed for this organization"
            )

    def _effective_mode(self, run: WorkflowRun, spec: ToolSpec) -> str:
        if run.mode == "dry_run":
            return "dry_run"
        account = self.db.scalar(
            select(IntegrationAccount).where(
                IntegrationAccount.organization_id == run.organization_id,
                IntegrationAccount.connector == spec.connector,
            )
        )
        return "sandbox" if account is not None and account.mode == "sandbox" else "dry_run"

    def _evidence(self, run: WorkflowRun, defn: WorkflowDefinition) -> dict[str, Any]:
        """What the approver sees next to the payload: the trigger and earlier AI outputs."""
        finals = final_step_runs(self.db, run.id)
        agent_ids = {s.id for s in defn.steps if isinstance(s, AgentStep)}
        agent_outputs = {
            sid: {"output": sr.output, "used_fallback": sr.used_fallback}
            for sid, sr in finals.items()
            if sid in agent_ids and sr.status == "succeeded"
        }
        return {"trigger": run.input, "agent_outputs": agent_outputs}

    def _finish(self, sr: StepRun, status: str, start: float, **fields: Any) -> None:
        sr.status = status
        sr.finished_at = _now()
        sr.duration_ms = int((time.perf_counter() - start) * 1000)
        for k, v in fields.items():
            setattr(sr, k, v)

    def _retry_or_dead_letter(
        self,
        run: WorkflowRun,
        step: AgentStep | ToolStep,
        sr: StepRun,
        exc: StepError,
        start: float,
    ) -> None:
        db = self.db
        sr = db.merge(sr)
        sr.error = str(exc)[:2000]
        sr.error_kind = "transient"
        if sr.attempt < step.retry.max_attempts:
            self._finish(sr, "retry_scheduled", start)
            delay = min(
                self.settings.max_backoff_seconds,
                step.retry.backoff_seconds * (2 ** (sr.attempt - 1)),
            )
            transition(
                db,
                run,
                "queued",
                lease_until=None,
                next_run_at=_now() + timedelta(seconds=delay),
                error=f"{step.id} attempt {sr.attempt}: {exc}"[:2000],
            )
            db.commit()
            return
        self._finish(sr, "dead_letter", start)
        self._dead_letter(run, step.id, sr)

    def _dead_letter(self, run: WorkflowRun, step_id: str, sr: StepRun) -> None:
        db = self.db
        if sr.status != "dead_letter":
            sr.status = "dead_letter"
        message = f"{step_id}: retries exhausted after {sr.attempt} attempt(s): {sr.error}"
        if transition(
            db,
            run,
            "dead_letter",
            finished_at=_now(),
            lease_until=None,
            error=message[:2000],
            error_step_id=step_id,
        ):
            audit.record(
                db,
                run.organization_id,
                None,
                "run.dead_letter",
                "run",
                run.id,
                {"step_id": step_id},
            )
        db.commit()

    def _fail_run(
        self,
        run: WorkflowRun,
        step_id: str | None,
        exc: StepError,
        sr: StepRun | None,
        start: float | None = None,
    ) -> None:
        db = self.db
        if sr is not None:
            sr = db.merge(sr)
            sr.error = str(exc)[:2000]
            sr.error_kind = "permanent"
            self._finish(sr, "failed", start or time.perf_counter())
        if transition(
            db,
            run,
            "failed",
            finished_at=_now(),
            lease_until=None,
            error=str(exc)[:2000],
            error_step_id=step_id,
        ):
            audit.record(
                db,
                run.organization_id,
                None,
                "run.failed",
                "run",
                run.id,
                {"step_id": step_id, "error": str(exc)[:500]},
            )
        db.commit()
        logger.info("run failed", extra={"run_id": run.id, "step_id": step_id})
