"""F-14 (forged X-Forwarded-For must not reset rate limits) and the read-only guest demo."""

from __future__ import annotations

from typing import Any

import pytest
from api_fixtures import Api
from starlette.requests import Request

from app.core.client_ip import UNRESOLVED, client_ip
from app.core.config import get_settings

PROXY = "198.51.100.1"  # the address the last trusted proxy appends


def _request(*xff: str, peer: str = "10.0.0.9") -> Request:
    headers = [(b"x-forwarded-for", v.encode()) for v in xff]
    return Request({"type": "http", "headers": headers, "client": (peer, 1234)})


def test_client_address_ignores_forged_entries() -> None:
    assert client_ip(_request("203.0.113.7"), 0) == "10.0.0.9"
    assert client_ip(_request(f"1.1.1.1, 203.0.113.7, {PROXY}"), 2) == "203.0.113.7"
    assert client_ip(_request("1.1.1.1", f"203.0.113.7, {PROXY}"), 2) == "203.0.113.7"
    assert client_ip(_request(f"garbage, {PROXY}"), 2) == UNRESOLVED
    assert client_ip(_request(PROXY), 2) == UNRESOLVED


def _bad_login(api: Api, xff: str | None = None) -> int:
    headers = {"X-Forwarded-For": xff} if xff else {}
    body = {"email": "nobody@example.com", "password": "wrong-password"}
    return api.client.post("/api/v1/auth/login", json=body, headers=headers).status_code


def test_forged_headers_do_not_reset_the_login_limit(
    api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "trusted_proxy_hops", 2)
    limit = get_settings().login_rate_limit_per_minute
    codes = [_bad_login(api, f"10.0.{i}.1, 203.0.113.7, {PROXY}") for i in range(limit + 2)]
    assert codes[:limit] == [401] * limit and codes[limit:] == [429, 429]
    assert _bad_login(api, f"203.0.113.8, {PROXY}") == 401  # another real client


def test_forged_header_is_ignored_when_no_proxy_is_trusted(api: Api) -> None:
    limit = get_settings().login_rate_limit_per_minute
    assert [_bad_login(api, f"10.1.{i}.1") for i in range(limit + 1)][-1] == 429


@pytest.fixture
def guest_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "guest_demo_enabled", True)


def _guest(api: Api) -> dict[str, str]:
    r = api.client.post("/api/v1/auth/guest")
    assert r.status_code == 200, r.text
    assert r.json()["role"] == "viewer"
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def test_guest_mode_is_off_by_default(api: Api) -> None:
    assert api.client.get("/api/v1/auth/guest").json() == {"enabled": False}
    assert api.client.post("/api/v1/auth/guest").status_code == 404


def test_guest_can_read_but_every_write_is_refused(api: Api, guest_on: None) -> None:
    h = _guest(api)
    me = api.client.get("/api/v1/auth/me", headers=h).json()
    assert me["is_guest"] is True and me["email"] == "viewer@demo.local"
    for path in ("/api/v1/templates", "/api/v1/workflows", "/api/v1/runs", "/api/v1/integrations"):
        assert api.client.get(path, headers=h).status_code == 200, path
    refused: list[tuple[str, str, dict[str, Any]]] = [
        ("POST", "/api/v1/templates/invoice-extraction/instantiate", {"json": {}}),
        ("POST", "/api/v1/workflows", {"json": {}}),
        ("POST", "/api/v1/sandbox/inbox", {"json": {"from": "a@example.com"}}),
        ("POST", "/api/v1/org/pause", {}),
        ("POST", "/api/v1/approvals/1/approve", {"json": {}}),
        ("POST", "/api/v1/runs/1/cancel", {}),
        ("POST", "/api/v1/auth/switch-org", {"json": {"organization_id": 1}}),
    ]
    for method, path, kw in refused:
        r = api.client.request(method, path, headers=h, **kw)
        assert r.status_code == 403, (method, path, r.status_code, r.text)


def test_password_login_of_the_same_account_is_not_a_guest(api: Api, guest_on: None) -> None:
    assert api.client.get("/api/v1/auth/me", headers=api.h("viewer")).json()["is_guest"] is False


def test_guest_token_dies_when_guest_mode_is_turned_off(
    api: Api, monkeypatch: pytest.MonkeyPatch, guest_on: None
) -> None:
    h = _guest(api)
    monkeypatch.setattr(get_settings(), "guest_demo_enabled", False)
    assert api.client.get("/api/v1/templates", headers=h).status_code == 401


def test_guest_mode_refuses_an_account_that_can_act(
    api: Api, monkeypatch: pytest.MonkeyPatch, guest_on: None
) -> None:
    for email in ("editor@demo.local", "admin@demo.local"):
        monkeypatch.setattr(get_settings(), "guest_demo_email", email)
        assert api.client.post("/api/v1/auth/guest").status_code == 503


def test_guest_logins_are_rate_limited(
    api: Api, monkeypatch: pytest.MonkeyPatch, guest_on: None
) -> None:
    monkeypatch.setattr(get_settings(), "guest_rate_limit_per_minute", 2)
    codes = [api.client.post("/api/v1/auth/guest").status_code for _ in range(3)]
    assert codes == [200, 200, 429]
