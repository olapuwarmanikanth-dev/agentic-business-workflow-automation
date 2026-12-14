"""Idempotent demo seed and database reset.

Two synthetic organizations, so tenant isolation can be demonstrated:

* **Northwind Demo** (``northwind``): one user per role, all four mock connectors, and a little
  synthetic sandbox data (CRM contacts, helpdesk tickets). Its email, ticketing and file
  connectors are switched to ``sandbox`` so the approval flow can be demonstrated; CRM stays in
  ``dry_run``, the default for every new integration.
* **Globex Sandbox** (``globex``): its own admin and a narrower scope policy. The Northwind
  admin is also a viewer here, to demonstrate switching organizations.

Demo users all share the password from DEMO_PASSWORD (env). They exist only for local or demo use.
"""

from __future__ import annotations

import logging
from pathlib import Path

from alembic.config import Config
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from alembic import command
from app.core.config import get_settings
from app.core.security import hash_password
from app.db.models import (
    CredentialMetadata,
    IntegrationAccount,
    Membership,
    MockCrmContact,
    MockTicket,
    Organization,
    ToolRegistryEntry,
    User,
)
from app.db.session import get_engine, get_sessionmaker
from app.tools.registry import SCOPES, TOOLS

logger = logging.getLogger(__name__)
BACKEND_DIR = Path(__file__).resolve().parents[1]

ORGS = {
    "northwind": (
        "Northwind Demo",
        sorted(s for s in SCOPES if s != "delete:files"),  # deleting files is not allowed here
    ),
    "globex": ("Globex Sandbox", ["compute", "read:email", "read:crm", "write:ticket"]),
}
DEMO_USERS = [
    # email, full name, {org slug: role}
    ("admin@demo.local", "Demo Admin", {"northwind": "admin", "globex": "viewer"}),
    ("editor@demo.local", "Demo Editor", {"northwind": "editor"}),
    ("approver@demo.local", "Demo Approver", {"northwind": "approver"}),
    ("viewer@demo.local", "Demo Viewer", {"northwind": "viewer"}),
    ("admin@globex.local", "Globex Admin", {"globex": "admin"}),
]
CONNECTOR_ACCOUNTS = [
    # connector, display name, credential env var (metadata only; mocks need no secret)
    ("email", "Shared support mailbox (mock)", "MOCK_EMAIL_API_KEY"),
    ("crm", "CRM (mock)", "MOCK_CRM_API_KEY"),
    ("ticketing", "Helpdesk (mock)", "MOCK_TICKETING_API_KEY"),
    ("files", "Document storage (mock)", "MOCK_FILES_API_KEY"),
]


# Demo choice for Northwind only (see module docstring). New accounts default to dry_run.
DEMO_SANDBOX_CONNECTORS = {"northwind": ("email", "ticketing", "files")}
CRM_CONTACTS = [
    # email, name, company, tier (all synthetic; example.* domains are reserved)
    ("dana.lee@example.com", "Dana Lee", "Lee Design Studio", "standard"),
    ("ops@contoso.example", "Contoso Operations", "Contoso Ltd", "enterprise"),
    ("sam.ortiz@example.org", "Sam Ortiz", "Ortiz Logistics", "priority"),
]
DEMO_TICKETS = [
    # title, priority, queue, status
    ("Cannot download last month's invoice", "normal", "billing", "resolved"),
    ("API returns timeout for bulk export", "high", "technical", "open"),
    ("Locked out after password reset", "urgent", "account", "open"),
    ("Question about annual plan pricing", "low", "general", "pending"),
]


def alembic_config(database_url: str | None = None) -> Config:
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    if database_url:
        cfg.set_main_option("sqlalchemy.url", database_url.replace("%", "%%"))
    return cfg


def seed_tool_registry(db: Session) -> None:
    """Mirror the in-code registry into the tool_registry table (for the UI and audits)."""
    for spec in TOOLS.values():
        row = db.get(ToolRegistryEntry, spec.name) or ToolRegistryEntry(name=spec.name)
        row.description = spec.description
        row.scope = spec.scope
        row.side_effect = spec.side_effect
        row.input_schema = spec.json_schema()
        row.timeout_seconds = spec.timeout_seconds
        db.add(row)


def seed_organizations(db: Session) -> dict[str, Organization]:
    orgs: dict[str, Organization] = {}
    for slug, (name, scopes) in ORGS.items():
        org = db.scalar(select(Organization).where(Organization.slug == slug))
        if org is None:
            org = Organization(slug=slug, name=name, allowed_scopes=scopes)
            db.add(org)
            db.flush()
        orgs[slug] = org
    return orgs


def seed_users(db: Session, orgs: dict[str, Organization], password: str) -> None:
    password_hash = hash_password(password)
    for email, full_name, roles in DEMO_USERS:
        user = db.scalar(select(User).where(User.email == email))
        if user is None:
            user = User(email=email, full_name=full_name, password_hash=password_hash)
            db.add(user)
            db.flush()
        for slug, role in roles.items():
            org = orgs[slug]
            exists = db.scalar(
                select(Membership).where(
                    Membership.user_id == user.id, Membership.organization_id == org.id
                )
            )
            if exists is None:
                db.add(Membership(user_id=user.id, organization_id=org.id, role=role))


def seed_integrations(db: Session, org: Organization) -> None:
    sandbox = DEMO_SANDBOX_CONNECTORS.get(org.slug, ())
    for connector, name, env_var in CONNECTOR_ACCOUNTS:
        account = db.scalar(
            select(IntegrationAccount).where(
                IntegrationAccount.organization_id == org.id,
                IntegrationAccount.connector == connector,
            )
        )
        if account is None:
            account = IntegrationAccount(
                organization_id=org.id,
                connector=connector,
                name=name,
                mode="sandbox" if connector in sandbox else "dry_run",
            )
            db.add(account)
            db.flush()
            db.add(
                CredentialMetadata(
                    integration_account_id=account.id, name="api_key", env_var=env_var
                )
            )


def seed_sandbox_data(db: Session, org: Organization) -> None:
    """Synthetic CRM contacts and helpdesk tickets, once per organization."""
    has_contacts = db.scalar(
        select(MockCrmContact.id).where(MockCrmContact.organization_id == org.id).limit(1)
    )
    if has_contacts is None:
        for email, name, company, tier in CRM_CONTACTS:
            db.add(
                MockCrmContact(
                    organization_id=org.id, email=email, name=name, company=company, tier=tier
                )
            )
    has_tickets = db.scalar(
        select(MockTicket.id).where(MockTicket.organization_id == org.id).limit(1)
    )
    if has_tickets is None:
        for title, priority, queue, status in DEMO_TICKETS:
            db.add(
                MockTicket(
                    organization_id=org.id,
                    title=title,
                    priority=priority,
                    queue=queue,
                    status=status,
                    customer_email=CRM_CONTACTS[0][0],
                )
            )


def seed_base(db: Session, password: str) -> dict[str, Organization]:
    seed_tool_registry(db)
    orgs = seed_organizations(db)
    seed_users(db, orgs, password)
    for org in orgs.values():
        seed_integrations(db, org)
    seed_sandbox_data(db, orgs["northwind"])
    return orgs


def seed_all(demo_password: str | None = None) -> None:
    configured = get_settings().demo_password
    password = demo_password or (configured.get_secret_value() if configured else None)
    if not password:
        raise SystemExit("DEMO_PASSWORD is not set (see .env.example)")
    with get_sessionmaker()() as db:
        seed_base(db, password)
        db.commit()
    logger.info("seed complete")
    print(
        "seed complete: tool registry, 2 organizations, demo users, "
        "mock integration accounts, sandbox CRM contacts and tickets"
    )


def reset_database() -> None:
    """Drop everything in the public schema, re-run migrations, re-seed."""
    with get_engine().begin() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE"))
        conn.execute(text("CREATE SCHEMA public"))
    command.upgrade(alembic_config(), "head")
    seed_all()
