"""Shared API dependencies: DB session, tenant context, role checks, pagination.

Every authenticated request resolves to a ``Tenant``: the user, the active organization (from
the token) and the role (re-read from the membership, never trusted from the token). Routers
must filter every query by ``tenant.org_id``; objects of another organization are reported as
404 so their existence is not disclosed.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated

import jwt
from fastapi import Depends, HTTPException, Query, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.security import decode_access_token
from app.db.models import Membership, Organization, User
from app.db.session import get_db

DbSession = Annotated[Session, Depends(get_db)]
_bearer = HTTPBearer(auto_error=False)

# What each role may do. Roles are cumulative only where listed explicitly.
EDIT_ROLES = ("admin", "editor")
RUN_ROLES = ("admin", "editor")
APPROVE_ROLES = ("admin", "approver")
ADMIN_ROLES = ("admin",)

# A guest token may only read; every other method is refused before any route runs.
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


@dataclass(frozen=True)
class Tenant:
    user: User
    org: Organization
    role: str

    @property
    def org_id(self) -> int:
        return self.org.id

    @property
    def user_id(self) -> int:
        return self.user.id


def is_guest(request: Request) -> bool:
    """True when the request was authenticated with a read-only guest token."""
    return bool(getattr(request.state, "guest", False))


def get_tenant(
    request: Request,
    db: DbSession,
    creds: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> Tenant:
    unauthorized = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Not authenticated",
        headers={"WWW-Authenticate": "Bearer"},
    )
    if creds is None:
        raise unauthorized
    try:
        payload = decode_access_token(creds.credentials)
        user_id = int(payload["sub"])
        org_id = int(payload["org"])
    except (jwt.PyJWTError, KeyError, ValueError, TypeError):
        raise unauthorized from None
    user = db.get(User, user_id)
    if user is None or not user.is_active:
        raise unauthorized
    if payload.get("guest") is True:
        s = get_settings()
        # Turning guest mode off, or pointing it at another account, revokes guest tokens.
        if not s.guest_demo_enabled or user.email.lower() != s.guest_demo_email.lower():
            raise unauthorized
        if request.method not in SAFE_METHODS:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="The guest demo is read-only. Run the project locally to make changes.",
            )
        request.state.guest = True
    membership = db.scalar(
        select(Membership).where(
            Membership.user_id == user_id, Membership.organization_id == org_id
        )
    )
    if membership is None:  # removed from the organization after the token was issued
        raise unauthorized
    return Tenant(user=user, org=membership.organization, role=membership.role)


CurrentTenant = Annotated[Tenant, Depends(get_tenant)]


def require_roles(*roles: str) -> Callable[[Tenant], Tenant]:
    def _check(tenant: CurrentTenant) -> Tenant:
        if tenant.role not in roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"This action needs one of the roles: {', '.join(roles)}",
            )
        return tenant

    return _check


Editor = Annotated[Tenant, Depends(require_roles(*EDIT_ROLES))]
Admin = Annotated[Tenant, Depends(require_roles(*ADMIN_ROLES))]


def not_found(what: str = "Resource") -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"{what} not found")


@dataclass(frozen=True)
class Page:
    page: int
    page_size: int

    @property
    def offset(self) -> int:
        return (self.page - 1) * self.page_size


def pagination(
    page: Annotated[int, Query(ge=1, le=100_000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 50,
) -> Page:
    return Page(page=page, page_size=page_size)


PageParams = Annotated[Page, Depends(pagination)]
