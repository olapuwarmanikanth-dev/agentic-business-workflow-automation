"""The client address used for rate limiting, safe against forged forwarding headers.

Any client can send its own ``X-Forwarded-For`` header. Reverse proxies such as Render's
append to that header instead of replacing it, so the left-most entries are chosen by the
client and must never be used to identify it. Only the entries appended by proxies we
operate behind can be trusted.

``TRUSTED_PROXY_HOPS`` is the number of such proxies. With ``n`` trusted proxies the client
address is the ``n``-th entry counted from the right:

    X-Forwarded-For: <anything the client sent>, <client address>, <proxy 1 address>
                                                  ^ n = 2

* ``n == 0`` (the default) ignores forwarding headers and uses the TCP peer address.
* With ``n > 0``, if the header has fewer than ``n`` entries or the chosen entry is not an
  IP address, every such request shares one bucket. Nothing the client sends can give it a
  fresh bucket.

The value of ``n`` depends on the deployment and must be checked there: too small and
clients behind the same proxy share a limit, too large and a forged entry is used.
"""

from __future__ import annotations

import ipaddress

from starlette.requests import Request

UNRESOLVED = "unresolved-forwarded-for"


def _forwarded_entries(request: Request) -> list[str]:
    # Several X-Forwarded-For lines are one list, in order (RFC 9110, section 5.3).
    values = request.headers.getlist("x-forwarded-for")
    return [part.strip() for value in values for part in value.split(",")]


def _as_ip(value: str) -> str | None:
    try:
        return str(ipaddress.ip_address(value))
    except ValueError:
        return None


def client_ip(request: Request, trusted_proxy_hops: int) -> str:
    """Return the address to rate-limit ``request`` by. See the module docstring."""
    if trusted_proxy_hops <= 0:
        return request.client.host if request.client else "unknown"
    entries = _forwarded_entries(request)
    if len(entries) < trusted_proxy_hops:
        return UNRESOLVED
    return _as_ip(entries[-trusted_proxy_hops]) or UNRESOLVED
