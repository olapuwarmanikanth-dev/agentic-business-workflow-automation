from __future__ import annotations

from fastapi import APIRouter

from app.api.deps import CurrentTenant
from app.api.schemas import ToolOut
from app.tools.registry import TOOLS

router = APIRouter(prefix="/api/v1/tools", tags=["tools"])


@router.get("", response_model=list[ToolOut])
def list_tools(_: CurrentTenant) -> list[ToolOut]:
    """The complete tool registry. There is no shell, SQL, URL-fetch or code-execution tool."""
    return [
        ToolOut(
            name=t.name,
            description=t.description,
            scope=t.scope,
            side_effect=t.side_effect,
            requires_approval=t.side_effect,
            timeout_seconds=t.timeout_seconds,
            input_schema=t.json_schema(),
            output_fields=list(t.output_fields),
        )
        for t in TOOLS.values()
    ]
