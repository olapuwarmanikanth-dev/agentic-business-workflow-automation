"""Prometheus-style ``GET /metrics``: platform-wide counters, no tenant names or content.

Disabled (404) unless ``METRICS_TOKEN`` is set; scrapers send ``Authorization: Bearer <token>``.
"""

from __future__ import annotations

import hmac
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Header, HTTPException
from fastapi.responses import PlainTextResponse
from sqlalchemy import func, select

from app.api.deps import DbSession
from app.core.config import get_settings
from app.db.models import Approval, UsageRecord, WorkflowRun

router = APIRouter(tags=["ops"])


@router.get("/metrics", response_class=PlainTextResponse, include_in_schema=False)
def metrics(
    db: DbSession, authorization: Annotated[str | None, Header(max_length=300)] = None
) -> str:
    token = get_settings().metrics_token
    if token is None:
        raise HTTPException(status_code=404, detail="Not found")
    expected = f"Bearer {token.get_secret_value()}"
    if not authorization or not hmac.compare_digest(authorization, expected):
        raise HTTPException(status_code=401, detail="Unauthorized")

    lines = [
        "# HELP wfauto_runs Workflow runs by status.",
        "# TYPE wfauto_runs gauge",
    ]
    for run_status, n in db.execute(
        select(WorkflowRun.status, func.count())
        .group_by(WorkflowRun.status)
        .order_by(WorkflowRun.status)
    ):
        lines.append(f'wfauto_runs{{status="{run_status}"}} {n}')
    due = db.scalar(
        select(func.count())
        .select_from(WorkflowRun)
        .where(WorkflowRun.status == "queued", WorkflowRun.next_run_at <= datetime.now(UTC))
    )
    pending = db.scalar(
        select(func.count()).select_from(Approval).where(Approval.status == "pending")
    )
    calls, fallbacks, tokens = db.execute(
        select(
            func.count(),
            func.count().filter(UsageRecord.used_fallback.is_(True)),
            func.coalesce(func.sum(UsageRecord.input_tokens + UsageRecord.output_tokens), 0),
        )
    ).one()
    lines += [
        "# HELP wfauto_queue_due Queued runs that are due now.",
        "# TYPE wfauto_queue_due gauge",
        f"wfauto_queue_due {due or 0}",
        "# HELP wfauto_approvals_pending Approvals waiting for a decision.",
        "# TYPE wfauto_approvals_pending gauge",
        f"wfauto_approvals_pending {pending or 0}",
        "# HELP wfauto_llm_calls_total Recorded agent-task calls.",
        "# TYPE wfauto_llm_calls_total counter",
        f"wfauto_llm_calls_total {calls}",
        "# HELP wfauto_llm_fallbacks_total Calls answered by the deterministic fallback.",
        "# TYPE wfauto_llm_fallbacks_total counter",
        f"wfauto_llm_fallbacks_total {fallbacks}",
        "# HELP wfauto_llm_tokens_total Input plus output tokens.",
        "# TYPE wfauto_llm_tokens_total counter",
        f"wfauto_llm_tokens_total {tokens}",
    ]
    return "\n".join(lines) + "\n"
