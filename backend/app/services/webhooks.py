"""Webhook signing: HMAC-SHA256 over ``<timestamp>.<raw body>``.

Each workflow's signing key is derived from ``WEBHOOK_MASTER_SECRET``, the organization slug and
the workflow key, so no per-workflow secret is ever stored. Rotating the master secret rotates
every key.
"""

from __future__ import annotations

import hashlib
import hmac

from app.core.config import get_settings

SIGNATURE_PREFIX = "sha256="
_CONTEXT = "wf-webhook:v1"


def signing_key(org_slug: str, workflow_key: str) -> str:
    master = get_settings().webhook_master_secret.get_secret_value().encode()
    message = f"{_CONTEXT}:{org_slug}:{workflow_key}".encode()
    return hmac.new(master, message, hashlib.sha256).hexdigest()


def sign(key: str, timestamp: str, body: bytes) -> str:
    mac = hmac.new(key.encode(), timestamp.encode() + b"." + body, hashlib.sha256)
    return SIGNATURE_PREFIX + mac.hexdigest()


def verify(key: str, timestamp: str, body: bytes, signature: str) -> bool:
    """Constant-time comparison of the expected and the presented signature."""
    return hmac.compare_digest(sign(key, timestamp, body), signature)
