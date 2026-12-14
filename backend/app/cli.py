"""Command-line tools.

Usage (from backend/):
    python -m app.cli migrate
    python -m app.cli seed
    python -m app.cli reset-db --yes
    python -m app.cli worker            # run the queue worker until Ctrl+C
    python -m app.cli worker --drain    # process what is due, then exit
    python -m app.cli webhook-secret <org_slug> <workflow_key>
    python -m app.cli purge [--days N] [--dry-run]
"""

from __future__ import annotations

import argparse
import contextlib
import sys


def cmd_migrate(_: argparse.Namespace) -> int:
    from alembic import command
    from app.seed import alembic_config

    command.upgrade(alembic_config(), "head")
    return 0


def cmd_seed(_: argparse.Namespace) -> int:
    from app.seed import seed_all

    seed_all()
    return 0


def cmd_reset_db(args: argparse.Namespace) -> int:
    if not args.yes:
        print("refusing to reset without --yes (this drops all data)", file=sys.stderr)
        return 2
    from app.seed import reset_database

    reset_database()
    return 0


def cmd_worker(args: argparse.Namespace) -> int:
    from app.core.config import get_settings
    from app.core.logging import configure_logging
    from app.db.session import get_sessionmaker
    from app.engine.queue import drain, run_worker
    from app.engine.scheduler import enqueue_due_schedules

    configure_logging(get_settings().log_level)
    maker = get_sessionmaker()
    if args.drain:
        with maker() as db:
            enqueue_due_schedules(db)
        print(f"processed {drain(maker)} run claim(s)")
        return 0
    with contextlib.suppress(KeyboardInterrupt):
        run_worker(maker)
    return 0


def cmd_webhook_secret(args: argparse.Namespace) -> int:
    """Print a workflow's webhook signing key (derived, never stored). Server-side only."""
    from app.services.webhooks import signing_key

    print(signing_key(args.org_slug, args.workflow_key))
    return 0


def cmd_purge(args: argparse.Namespace) -> int:
    import json
    from dataclasses import asdict

    from app.core.config import get_settings
    from app.db.session import get_sessionmaker
    from app.services.retention import purge

    days = args.days or get_settings().retention_days
    with get_sessionmaker()() as db:
        report = purge(db, days, dry_run=args.dry_run)
    print(json.dumps({"dry_run": args.dry_run, "days": days, **asdict(report)}))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="wf-automation")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("migrate", help="apply Alembic migrations").set_defaults(func=cmd_migrate)
    sub.add_parser(
        "seed", help="seed tool registry, demo orgs, users, mock integrations"
    ).set_defaults(func=cmd_seed)
    reset = sub.add_parser("reset-db", help="drop and recreate schema via Alembic, then seed")
    reset.add_argument("--yes", action="store_true")
    reset.set_defaults(func=cmd_reset_db)

    worker = sub.add_parser("worker", help="run the queue worker")
    worker.add_argument("--drain", action="store_true", help="process due runs, then exit")
    worker.set_defaults(func=cmd_worker)

    secret = sub.add_parser("webhook-secret", help="print a workflow's webhook signing key")
    secret.add_argument("org_slug")
    secret.add_argument("workflow_key")
    secret.set_defaults(func=cmd_webhook_secret)

    purge = sub.add_parser("purge", help="scrub content of finished runs older than N days")
    purge.add_argument("--days", type=int, default=None, help="default: RETENTION_DAYS")
    purge.add_argument("--dry-run", action="store_true", help="only count what would be purged")
    purge.set_defaults(func=cmd_purge)

    args = parser.parse_args(argv)
    result: int = args.func(args)
    return result


if __name__ == "__main__":
    raise SystemExit(main())
