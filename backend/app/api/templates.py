from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from app.api.deps import CurrentTenant, DbSession, Editor, not_found
from app.api.schemas import InstantiateIn, TemplateOut, TemplateSummaryOut, WorkflowDetailOut
from app.api.workflows import _detail
from app.services import workflows as svc
from app.workflows.library import get_template, load_templates

router = APIRouter(prefix="/api/v1/templates", tags=["templates"])


def _summary(t: dict[str, Any]) -> TemplateSummaryOut:
    d = t["definition"]
    return TemplateSummaryOut(
        key=t["key"],
        name=t["name"],
        description=t["description"],
        trigger=d["trigger"],
        input_schema=d["input_schema"],
        steps=[
            {"id": s["id"], "kind": s["kind"], "task": s.get("task"), "tool": s.get("tool")}
            for s in d["steps"]
        ],
        sample_input=t["sample_input"],
    )


@router.get("", response_model=list[TemplateSummaryOut])
def list_templates(_: CurrentTenant) -> list[TemplateSummaryOut]:
    return [_summary(t) for t in load_templates().values()]


@router.get("/{key}", response_model=TemplateOut)
def template_detail(key: str, _: CurrentTenant) -> TemplateOut:
    t = get_template(key)
    if t is None:
        raise not_found("Template")
    return TemplateOut(
        **_summary(t).model_dump(), definition=t["definition"], expected=t.get("expected")
    )


@router.post("/{key}/instantiate", response_model=WorkflowDetailOut, status_code=201)
def instantiate(key: str, body: InstantiateIn, tenant: Editor, db: DbSession) -> WorkflowDetailOut:
    """Create a workflow from a template, published by default. All or nothing."""
    t = get_template(key)
    if t is None:
        raise not_found("Template")
    definition = dict(t["definition"])
    name = body.name or t["name"]
    definition["name"] = name
    try:
        wf = svc.create_workflow(
            db, tenant, body.key or key, name, t["description"], definition, template=key
        )
        if body.publish:
            version = svc.get_version(db, wf, 1)
            assert version is not None
            svc.publish(db, tenant, wf, version)
    except svc.WorkflowError as exc:
        db.rollback()
        detail: str | dict[str, object] = (
            {"message": exc.message, "errors": exc.errors} if exc.errors else exc.message
        )
        raise HTTPException(status_code=exc.status_code, detail=detail) from None
    db.commit()
    return _detail(db, wf)
