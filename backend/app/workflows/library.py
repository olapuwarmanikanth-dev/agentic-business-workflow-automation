"""Ready-made workflow templates (``app/workflows/templates/*.json``).

Each template has a definition, a synthetic ``sample_input`` and, once reviewed, an
``expected`` block: the golden dry-run outcome (step statuses and outputs) that the test suite
checks on every change.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

from app.workflows.definition import WorkflowDefinition

TEMPLATE_DIR = Path(__file__).with_name("templates")


@lru_cache
def load_templates() -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for path in sorted(TEMPLATE_DIR.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        WorkflowDefinition.model_validate(data["definition"])  # fail fast on a broken template
        out[data["key"]] = data
    return out


def get_template(key: str) -> dict[str, Any] | None:
    return load_templates().get(key)
