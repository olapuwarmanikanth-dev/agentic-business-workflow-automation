"""Command-line tools.

Usage (from backend/):
    python -m app.cli migrate
    python -m app.cli seed
    python -m app.cli reset-db --yes
    python -m app.cli worker            # run the queue worker until Ctrl+C
    python -m app.cli worker --drain    # process what is due, then exit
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

    args = parser.parse_args(argv)
    result: int = args.func(args)
    return result


if __name__ == "__main__":
    raise SystemExit(main())
