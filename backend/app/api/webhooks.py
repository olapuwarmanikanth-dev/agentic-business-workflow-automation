"""Signed webhook trigger: ``POST /api/v1/webhooks/{org_slug}/{workflow_key}``.

Required headers:
    X-Webhook-Timestamp  Unix seconds; rejected outside WEBHOOK_TOLERANCE_SECONDS
    X-Webhook-Signature  ``sha256=`` + hex HMAC-SHA256 of ``<timestamp>.<raw body>``
    X-Webhook-Delivery   Sender's unique delivery ID; a repeated ID returns the existing run

Every authentication failure gets the same 401 answer, so the endpoint does not reveal which
organizations or workflows exist.
"""

from __future__ import annotations

import json
import logging
import time
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response, status
from pydantic import BaseModel
from sqlalchemy import select

from app.api.deps import DbSession
from app.core.config import get_settings
from app.core.ratelimit import rate_limit
from app.db.models import Organization, Workflow
from app.services import webhooks as hooks
from app.services import workflows as wf_svc
from app.services.runs import create_run, published_definition

router = APIRouter(prefix="/api/v1/webhooks", tags=["webhooks"])
logger = logging.getLogger("app.webhooks")

MAX_BODY_BYTES = 256 * 1024
DELIVERY_PATTERN = r"^[A-Za-z0-9._:-]{1,100}$"
UNAUTHORIZED = "Invalid or missing webhook signature"


class WebhookOut(BaseModel):
    run_id: int
    status: str
    duplicate: bool


async def raw_body(request: Request) -> bytes:
    """The exact bytes that were signed (size-capped before parsing)."""
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > MAX_BODY_BYTES:
        raise HTTPException(status_code=413, detail="Payload too large")
    body = await request.body()
    if len(body) > MAX_BODY_BYTES:
        raise HTTPException(status_code=413, detail="Payload too large")
    return body


def _deny(reason: str, org_slug: str, workflow_key: str) -> HTTPException:
    logger.warning(
        "webhook rejected", extra={"reason": reason, "org": org_slug, "workflow": workflow_key}
    )
    return HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=UNAUTHORIZED)


@router.post(
    "/{org_slug}/{workflow_key}",
    response_model=WebhookOut,
    status_code=202,
    dependencies=[Depends(rate_limit("webhook", 120))],
)
def receive(
    org_slug: str,
    workflow_key: str,
    db: DbSession,
    response: Response,
    body: Annotated[bytes, Depends(raw_body)],
    x_webhook_timestamp: Annotated[str | None, Header(max_length=20)] = None,
    x_webhook_signature: Annotated[str | None, Header(max_length=100)] = None,
    x_webhook_delivery: Annotated[str | None, Header(pattern=DELIVERY_PATTERN)] = None,
) -> WebhookOut:
    if not (x_webhook_timestamp and x_webhook_signature and x_webhook_delivery):
        raise _deny("missing headers", org_slug, workflow_key)
    if not x_webhook_timestamp.isdigit():
        raise _deny("bad timestamp", org_slug, workflow_key)
    if abs(time.time() - int(x_webhook_timestamp)) > get_settings().webhook_tolerance_seconds:
        raise _deny("timestamp outside tolerance", org_slug, workflow_key)

    # The signature is checked before anything about the target is revealed.
    key = hooks.signing_key(org_slug, workflow_key)
    if not hooks.verify(key, x_webhook_timestamp, body, x_webhook_signature):
        raise _deny("bad signature", org_slug, workflow_key)
    wf = db.scalar(
        select(Workflow)
        .join(Organization, Organization.id == Workflow.organization_id)
        .where(Organization.slug == org_slug, Workflow.key == workflow_key)
    )
    if wf is None:
        raise _deny("unknown workflow", org_slug, workflow_key)

    try:
        _, defn = published_definition(db, wf)
    except wf_svc.WorkflowError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from None
    if defn.trigger.type != "webhook":
        raise HTTPException(status_code=409, detail="This workflow is not triggered by webhooks")
    try:
        payload: Any = json.loads(body or b"{}")
    except ValueError:
        raise HTTPException(status_code=422, detail="Body must be JSON") from None
    if not isinstance(payload, dict):
        raise HTTPException(status_code=422, detail="Body must be a JSON object")

    try:
        run, created = create_run(
            db,
            wf,
            payload,
            trigger_type="webhook",
            created_by=None,
            idempotency_key=f"webhook:{x_webhook_delivery}",
        )
    except wf_svc.WorkflowError as exc:
        detail: str | dict[str, object] = (
            {"message": exc.message, "errors": exc.errors} if exc.errors else exc.message
        )
        raise HTTPException(status_code=exc.status_code, detail=detail) from None
    db.commit()
    if not created:
        response.status_code = status.HTTP_200_OK
    return WebhookOut(run_id=run.id, status=run.status, duplicate=not created)
