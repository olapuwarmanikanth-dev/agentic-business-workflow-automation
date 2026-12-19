from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import func, select

from app.api.deps import CurrentTenant, DbSession, is_guest
from app.api.schemas import LoginIn, MeOut, OrgMembershipOut, SwitchOrgIn, TokenOut
from app.core.config import get_settings
from app.core.ratelimit import rate_limit
from app.core.security import create_access_token, verify_password
from app.db.models import Membership, User
from app.services import audit

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


def _memberships(db: DbSession, user_id: int) -> list[Membership]:
    return list(
        db.scalars(select(Membership).where(Membership.user_id == user_id).order_by(Membership.id))
    )


@router.post(
    "/login",
    response_model=TokenOut,
    dependencies=[Depends(rate_limit("login", lambda: get_settings().login_rate_limit_per_minute))],
)
def login(body: LoginIn, db: DbSession) -> TokenOut:
    invalid = HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid credentials")
    user = db.scalar(select(User).where(func.lower(User.email) == body.email.strip().lower()))
    ok = verify_password(body.password, user.password_hash if user else None)
    if user is None or not ok or not user.is_active:
        audit.record(db, None, None, "auth.login_failed", "user", "-", {})
        db.commit()
        raise invalid
    memberships = _memberships(db, user.id)
    chosen = next(
        (
            m
            for m in memberships
            if body.organization_id is None or m.organization_id == body.organization_id
        ),
        None,
    )
    if chosen is None:  # no membership, or not a member of the requested organization
        audit.record(db, None, user.id, "auth.login_failed", "user", user.id, {"reason": "org"})
        db.commit()
        raise invalid
    token, expires_in = create_access_token(user.id, chosen.organization_id)
    audit.record(db, chosen.organization_id, user.id, "auth.login", "user", user.id, {})
    db.commit()
    return TokenOut(
        access_token=token,
        expires_in=expires_in,
        organization_id=chosen.organization_id,
        role=chosen.role,
    )


@router.get("/guest")
def guest_status() -> dict[str, bool]:
    """Whether the read-only guest demo is available (the sign-in page shows a button)."""
    return {"enabled": get_settings().guest_demo_enabled}


@router.post(
    "/guest",
    response_model=TokenOut,
    dependencies=[Depends(rate_limit("guest", lambda: get_settings().guest_rate_limit_per_minute))],
)
def guest_login(db: DbSession) -> TokenOut:
    """Sign in as the configured read-only demo member, without a password.

    Refused unless guest mode is on and the account is a viewer in every organization, so a
    misconfiguration can never hand out a session that could edit, run or approve.
    """
    s = get_settings()
    if not s.guest_demo_enabled:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")
    unavailable = HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="The guest demo is not available."
    )
    user = db.scalar(select(User).where(func.lower(User.email) == s.guest_demo_email.lower()))
    if user is None or not user.is_active:
        raise unavailable
    memberships = _memberships(db, user.id)
    if not memberships or any(m.role != "viewer" for m in memberships):
        raise unavailable
    chosen = memberships[0]
    token, expires_in = create_access_token(user.id, chosen.organization_id, guest=True)
    audit.record(db, chosen.organization_id, user.id, "auth.guest_login", "user", user.id, {})
    db.commit()
    return TokenOut(
        access_token=token,
        expires_in=expires_in,
        organization_id=chosen.organization_id,
        role=chosen.role,
    )


@router.post("/switch-org", response_model=TokenOut)
def switch_org(body: SwitchOrgIn, tenant: CurrentTenant, db: DbSession) -> TokenOut:
    membership = db.scalar(
        select(Membership).where(
            Membership.user_id == tenant.user_id,
            Membership.organization_id == body.organization_id,
        )
    )
    if membership is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Organization not found")
    token, expires_in = create_access_token(tenant.user_id, membership.organization_id)
    audit.record(
        db,
        membership.organization_id,
        tenant.user_id,
        "auth.switch_org",
        "organization",
        membership.organization_id,
        {"from_organization_id": tenant.org_id},
    )
    db.commit()
    return TokenOut(
        access_token=token,
        expires_in=expires_in,
        organization_id=membership.organization_id,
        role=membership.role,
    )


@router.get("/me", response_model=MeOut)
def me(tenant: CurrentTenant, db: DbSession, request: Request) -> MeOut:
    return MeOut(
        is_guest=is_guest(request),
        id=tenant.user.id,
        email=tenant.user.email,
        full_name=tenant.user.full_name,
        organization_id=tenant.org_id,
        organization_name=tenant.org.name,
        role=tenant.role,
        memberships=[
            OrgMembershipOut(
                organization_id=m.organization_id,
                organization_name=m.organization.name,
                role=m.role,
            )
            for m in _memberships(db, tenant.user_id)
        ],
    )
