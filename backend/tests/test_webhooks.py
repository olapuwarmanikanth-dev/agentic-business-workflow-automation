"""Signed webhook trigger: signature, timestamp window, delivery dedupe, uniform 401s."""

from __future__ import annotations

import json
import logging
import time
from typing import Any

import pytest
from api_fixtures import Api
from sqlalchemy import func, select

from app.cli import main as cli
from app.core.config import get_settings
from app.db.models import WorkflowRun
from app.services.webhooks import sign, signing_key
from app.workflows.library import load_templates

TICKET = load_templates()["support-ticket-classification"]["sample_input"]
URL = "/api/v1/webhooks/northwind/support-ticket-classification"


def post(
    api: Api,
    payload: Any = None,
    *,
    url: str = URL,
    delivery: str = "dlv-1",
    ts: int | None = None,
    key: str | None = None,
    body: bytes | None = None,
    signature: str | None = None,
    drop: tuple[str, ...] = (),
) -> Any:
    raw = (
        body
        if body is not None
        else json.dumps(payload if payload is not None else TICKET).encode()
    )
    stamp = str(ts if ts is not None else int(time.time()))
    org, wf = url.rsplit("/", 2)[-2:]
    sig = signature or sign(key or signing_key(org, wf), stamp, raw)
    headers = {
        "Content-Type": "application/json",
        "X-Webhook-Timestamp": stamp,
        "X-Webhook-Signature": sig,
        "X-Webhook-Delivery": delivery,
    }
    for h in drop:
        headers.pop(h)
    return api.client.post(url, content=raw, headers=headers)


def runs(api: Api) -> int:
    with api.maker() as db:
        return int(db.scalar(select(func.count()).select_from(WorkflowRun)) or 0)


@pytest.fixture
def hook(api: Api) -> dict[str, Any]:
    return api.from_template("support-ticket-classification")


def test_signed_delivery_starts_a_run(api: Api, hook: dict[str, Any]) -> None:
    r = post(api)
    assert r.status_code == 202, r.text
    out = r.json()
    assert out["duplicate"] is False and out["status"] == "queued"
    run = api.run(out["run_id"])
    assert run["trigger_type"] == "webhook" and run["created_by"] is None
    assert run["input"]["subject"] == TICKET["subject"]
    api.drain()
    assert api.run(out["run_id"])["status"] in ("succeeded", "waiting_approval")


def test_duplicate_delivery_returns_the_same_run(api: Api, hook: dict[str, Any]) -> None:
    first = post(api).json()
    again = post(api, ts=int(time.time()) + 1)  # a retry is re-signed with a new timestamp
    assert again.status_code == 200
    assert again.json() == {**first, "duplicate": True}
    assert runs(api) == 1
    assert post(api, delivery="dlv-2").status_code == 202
    assert runs(api) == 2


@pytest.mark.parametrize(
    "case",
    ["bad_signature", "tampered_body", "missing_signature", "missing_delivery", "old", "future"],
)
def test_authentication_failures_are_uniform(api: Api, hook: dict[str, Any], case: str) -> None:
    now = int(time.time())
    tolerance = get_settings().webhook_tolerance_seconds
    if case == "bad_signature":
        r = post(api, signature="sha256=" + "0" * 64)
    elif case == "tampered_body":
        raw = json.dumps(TICKET).encode()
        good = sign(signing_key("northwind", "support-ticket-classification"), str(now), raw)
        r = post(api, body=raw.replace(b"urgent", b"minor"), signature=good, ts=now)
    elif case == "missing_signature":
        r = post(api, drop=("X-Webhook-Signature",))
    elif case == "missing_delivery":
        r = post(api, drop=("X-Webhook-Delivery",))
    elif case == "old":
        r = post(api, ts=now - tolerance - 5)
    else:
        r = post(api, ts=now + tolerance + 5)
    assert r.status_code == 401, r.text
    assert r.json() == {"detail": "Invalid or missing webhook signature"}
    assert runs(api) == 0


def test_unknown_targets_look_like_bad_signatures(api: Api, hook: dict[str, Any]) -> None:
    # Unknown workflow and unknown organization, both correctly signed for their own path.
    for url in (
        "/api/v1/webhooks/northwind/nope",
        "/api/v1/webhooks/acme/support-ticket-classification",
    ):
        r = post(api, url=url)
        assert r.status_code == 401 and r.json()["detail"] == "Invalid or missing webhook signature"
    # A key is bound to its organization: Northwind's key does not work for Globex's workflow.
    other = "/api/v1/webhooks/globex/support-ticket-classification"
    r = post(api, url=other, key=signing_key("northwind", "support-ticket-classification"))
    assert r.status_code == 401


def test_non_webhook_or_paused_workflows_refuse(api: Api, hook: dict[str, Any]) -> None:
    api.from_template("inbound-email-triage")
    r = post(api, url="/api/v1/webhooks/northwind/inbound-email-triage")
    assert r.status_code == 409
    api.client.post(f"/api/v1/workflows/{hook['id']}/pause", headers=api.h("editor"))
    assert post(api).status_code == 409
    assert runs(api) == 0


def test_body_is_validated(api: Api, hook: dict[str, Any]) -> None:
    r = post(api, {"subject": "missing fields"})
    assert r.status_code == 422 and r.json()["detail"]["errors"]
    assert post(api, body=b"[1, 2]", delivery="d2").status_code == 422
    assert post(api, body=b"not json", delivery="d3").status_code == 422
    assert post(api, {**TICKET, "run_shell": "rm -rf /"}, delivery="d4").status_code == 422
    big = json.dumps({**TICKET, "description": "x" * 300_000}).encode()
    assert post(api, body=big, delivery="d5").status_code == 413
    assert runs(api) == 0


def test_rejections_are_logged_without_the_signature(
    api: Api, hook: dict[str, Any], caplog: pytest.LogCaptureFixture
) -> None:
    secret_sig = "sha256=" + "ab" * 32
    with caplog.at_level(logging.WARNING, logger="app.webhooks"):
        post(api, signature=secret_sig)
    [rec] = [r for r in caplog.records if r.getMessage() == "webhook rejected"]
    assert rec.__dict__["reason"] == "bad signature"
    assert secret_sig not in caplog.text


def test_signing_key_cli_and_derivation(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    assert cli(["webhook-secret", "northwind", "support-ticket-classification"]) == 0
    printed = capsys.readouterr().out.strip()
    assert printed == signing_key("northwind", "support-ticket-classification")
    assert len(printed) == 64
    assert signing_key("northwind", "a") != signing_key("northwind", "b")
    assert signing_key("northwind", "a") != signing_key("globex", "a")
    from pydantic import SecretStr

    monkeypatch.setattr(get_settings(), "webhook_master_secret", SecretStr("rotated-" + "x" * 40))
    assert signing_key("northwind", "support-ticket-classification") != printed
