"""Templates: listing, instantiation, and golden dry-run outcomes.

The golden ``expected`` block of every template is checked here. To regenerate it after an
intentional change, run ``UPDATE_GOLDEN=1 pytest tests/test_templates.py`` and review the diff
of ``app/workflows/templates/*.json`` before committing.
"""

from __future__ import annotations

import json
import os
from typing import Any

import pytest
from api_fixtures import Api

from app.workflows.library import TEMPLATE_DIR, load_templates

KEYS = sorted(load_templates())
UPDATE = os.environ.get("UPDATE_GOLDEN") == "1"


def outcome(run: dict[str, Any]) -> dict[str, Any]:
    final: dict[str, dict[str, Any]] = {}
    for s in run["steps"]:  # ordered by position, attempt: the last one wins
        final[s["step_id"]] = {"status": s["status"], "output": s["output"]}
    return {"status": run["status"], "steps": final}


def test_six_templates_are_listed(api: Api) -> None:
    r = api.client.get("/api/v1/templates", headers=api.h("viewer"))
    assert r.status_code == 200
    assert sorted(t["key"] for t in r.json()) == [
        "document-intake",
        "inbound-email-triage",
        "invoice-extraction",
        "meeting-action-items",
        "support-ticket-classification",
        "weekly-report",
    ]
    detail = api.client.get("/api/v1/templates/invoice-extraction", headers=api.h("viewer")).json()
    assert detail["sample_input"]["document_name"] == "northwind-supplies-dec.txt"
    assert detail["expected"]["status"] == "succeeded"


def test_instantiate_rules(api: Api) -> None:
    assert (
        api.client.post(
            "/api/v1/templates/invoice-extraction/instantiate", headers=api.h("viewer"), json={}
        ).status_code
        == 403
    )
    assert (
        api.client.post(
            "/api/v1/templates/nope/instantiate", headers=api.h("editor"), json={}
        ).status_code
        == 404
    )
    wf = api.from_template("invoice-extraction")
    assert wf["template"] == "invoice-extraction" and wf["published_version_no"] == 1
    again = api.client.post(
        "/api/v1/templates/invoice-extraction/instantiate", headers=api.h("editor"), json={}
    )
    assert again.status_code == 409
    draft = api.from_template("invoice-extraction", key="invoice-draft", publish=False)
    assert draft["published_version_no"] is None


def test_globex_cannot_publish_templates_outside_its_scopes(api: Api) -> None:
    r = api.client.post(
        "/api/v1/templates/invoice-extraction/instantiate",
        headers=api.h("admin@globex.local"),
        json={},
    )
    assert r.status_code == 422
    assert any("not allowed for this organization" in e for e in r.json()["detail"]["errors"])
    # all or nothing: no half-created workflow is left behind
    assert api.client.get("/api/v1/workflows", headers=api.h("admin@globex.local")).json() == []


@pytest.mark.parametrize("key", KEYS)
def test_golden_dry_run(api: Api, key: str) -> None:
    template = load_templates()[key]
    wf = api.from_template(key)
    r = api.start(wf["id"], template["sample_input"], dry_run=True)
    assert r.status_code == 201, r.text
    api.drain()
    got = outcome(api.run(r.json()["id"]))
    if UPDATE:
        path = TEMPLATE_DIR / f"{key}.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["expected"] = got
        path.write_text(
            json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n"
        )
        load_templates.cache_clear()
        pytest.skip("golden output updated; review the diff")
    assert template.get("expected"), f"{key} has no golden expected output"
    assert got == template["expected"]
    # a dry run never touches the sandbox
    assert all(
        not (s["output"] or {}).get("ticket_id") and not (s["output"] or {}).get("message_id")
        for s in got["steps"].values()
    )
