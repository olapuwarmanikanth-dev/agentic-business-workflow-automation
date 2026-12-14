# Implementation Plan and Acceptance Criteria

| Phase | Scope | Acceptance (verified by running) |
|---|---|---|
| 1 | Design: workflow model and state machine, threat model, tool permission model, data model, traceability | Docs reviewed against the blueprint |
| 2 | Backend scaffold: config, logging with redaction, models and migration, auth, organizations and roles with tenant isolation, workflow CRUD, versioning, publish, clone, pause | pytest: migrations, auth, tenant isolation, definition validation, versioning |
| 3 | Engine: Postgres queue worker, step executor, references and guards, tool registry, mock connectors, approvals, dry-run and sandbox, retries and backoff, dead letter, idempotency, cancellation, replay, kill switch, limits; templates with golden samples | pytest: state transitions, retries, idempotency, duplicate prevention, approval rules, cancellation, golden template outputs |
| 4 | LLM adapter: mock provider (deterministic), Anthropic adapter, bounded tasks with output schemas, fallbacks, usage records, prompt-injection fixtures | pytest with mock LLM and a mocked HTTP transport; malformed-output and provider-down tests |
| 5 | Frontend: login, dashboard metrics, workflows and templates, visual step view, run timeline, approvals queue, connectors sandbox, audit; Playwright E2E for trigger → extract → approval → mock action → audit | vitest + Playwright green |
| 6 | Webhooks (HMAC, timestamp, dedupe), schedule and event triggers, rate limits, security headers, retention command, security test suite | security tests green |
| 7 | CI (ruff, mypy, pytest + Postgres, frontend, E2E, Docker compose smoke, gitleaks), Dockerfiles, compose, Render blueprint | CI green on GitHub |
| 8 | README, case study, demo script, final traceability audit, clean-clone check | clean clone follows the README |

## Assumptions

1. No real external integrations. Mock connectors write to sandbox tables, and `live` mode is not implemented.
2. The job queue is Postgres (`SKIP LOCKED`), not Redis/Celery. See architecture.md.
3. Workflows are linear lists of steps with `when` guards. Branching graphs and loops are out of scope for v1.
4. Schedules use `every_minutes` intervals, not full cron syntax.
