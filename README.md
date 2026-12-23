# Agentic Business Workflow Automation

[![CI](https://github.com/olapuwarmanikanth-dev/agentic-business-workflow-automation/actions/workflows/ci.yml/badge.svg)](https://github.com/olapuwarmanikanth-dev/agentic-business-workflow-automation/actions/workflows/ci.yml)
![Python 3.12](https://img.shields.io/badge/python-3.12-blue)
![TypeScript](https://img.shields.io/badge/typescript-strict-blue)
![License: MIT](https://img.shields.io/badge/license-MIT-green)

> 📘 **[Project guide](docs/PROJECT_GUIDE.md)**: what it does, how it works, every feature, and how to make your own copy for your requirements, on one page.

**Live demo:** https://wf-automation-web.onrender.com — Free plan: the first request after a quiet period can take 30–60 seconds while the service wakes up. Demo credentials are not published; run the project locally (see [Run it](#run-it)) to sign in with your own `DEMO_PASSWORD`.

**Guest access:** a read-only guest sign-in (no password, every write refused by the server) is implemented and tested; see [docs/security.md](docs/security.md#read-only-guest-demo). It is switched on with `GUEST_DEMO_ENABLED=true` and is enabled on the live demo above: the sign-in page shows only a demo picker; choose "Guest (read-only)" and press "Enter the demo". The email and password form appears when guest mode is off (for example, a local run), or with `?password=1` on the sign-in page.

**No coding? Customize Workflow Automation in your browser:** [open the chat customizer](https://olapuwarmanikanth-dev.github.io/project-guide/customize/?project=workflow) (English, Telugu, Hindi, Tamil, Kannada). Tell it your name, organisation and brand colour, check the plan and download your own copy as a ZIP. It is built inside your browser; nothing is uploaded.

A platform for business workflows where an AI model does the reading and classifying, and **people stay in control of every action**. A workflow is a versioned list of typed steps:

- **AI tasks** (classify, extract, draft, score, summarize, route, …) return schema-validated JSON and have a deterministic fallback.
- **Tools** (send email, create ticket, update CRM, store file, refund) run only with the permission scopes the organization granted.
- Every side effect waits for a human to approve the **exact payload**. The tool then runs exactly once, and the whole run is audited.

> **All data is synthetic and every connector is a mock.** Email, CRM, ticketing and file storage are sandbox tables. Nothing is sent anywhere. The default AI provider is a deterministic mock, so the demo and CI need no API key.

| Approve the exact payload (SHA-256 pinned) with its evidence | Run timeline after both approvals |
|---|---|
| ![Approval](docs/screenshots/04-approval-exact-payload.png) | ![Run timeline](docs/screenshots/05-run-succeeded.png) |

| Dashboard | Audit log |
|---|---|
| ![Dashboard](docs/screenshots/08-dashboard.png) | ![Audit log](docs/screenshots/07-audit-log.png) |

The screenshots are taken by the Playwright suite (`frontend/e2e/workflow.spec.ts`) during a real run, not edited by hand.

## ▶ Animated video guide

<a href="https://olapuwarmanikanth-dev.github.io/project-guide/?p=workflow&lang=en"><img src="docs/guide/animated-guide.gif" width="720" alt="Animated guide to Agentic Business Workflow Automation: how it works, a step-by-step tour, how to fit it to your requirements and how to get your own copy"></a>

**Watch the full video in your language:** [English](https://olapuwarmanikanth-dev.github.io/project-guide/?p=workflow&lang=en) · [తెలుగు](https://olapuwarmanikanth-dev.github.io/project-guide/?p=workflow&lang=te) · [हिन्दी](https://olapuwarmanikanth-dev.github.io/project-guide/?p=workflow&lang=hi) · [தமிழ்](https://olapuwarmanikanth-dev.github.io/project-guide/?p=workflow&lang=ta) · [ಕನ್ನಡ](https://olapuwarmanikanth-dev.github.io/project-guide/?p=workflow&lang=kn)

The video covers what the project is, how it works, its features, how to try it, a step-by-step tour, how to fit it to your requirements, and how to get your own copy. You can switch the language at any time in the player. The preview above is in English and runs faster than the full video.

## What it does

- **Six reviewed templates**:
  - inbound email triage (event trigger)
  - invoice extraction
  - support-ticket classification (signed webhook)
  - meeting action items
  - document intake
  - weekly report (schedule)

  Each template has a golden expected result that the tests check.
- **Workflow definitions** are versioned JSON. Steps reference earlier outputs (`$.steps.extract.output.total`) and can carry `when` guards. Every definition has limits (LLM calls, tokens, cost, run time). Publishing checks tool scopes against the organization's grants and the limits against its budget, and pins a SHA-256 of the definition.
- **Execution engine**:
  - Postgres queue (`FOR UPDATE SKIP LOCKED`) with leases.
  - Explicit run and step state machines.
  - Retries with backoff, then a dead-letter state.
  - Cancellation, a concurrency cap, and a kill switch per organization and global.
  - A downloadable JSON report per run: steps, approvals with payload hashes, audit events.
  - Replay from the failed step that reuses verified outputs and **never repeats a side effect**.
- **Approvals**: the approver sees the tool, the target, the exact payload, its SHA-256 and the evidence (input and AI outputs). The tool runs only with that payload. An exactly-once ledger keyed `run:<id>:step:<step>` makes retries and replays safe. Approvers cannot approve their own runs unless they are admin. A rejection needs a reason.
- **Dry run vs. sandbox**: a run writes to the sandbox only if both the run and the integration are in sandbox mode. Otherwise the action is recorded as `would_execute`.
- **Triggers**:
  - manual, with an `Idempotency-Key`
  - mock inbox events
  - schedules
  - signed webhooks: HMAC-SHA256 over `timestamp.body`, a key derived per organization and workflow and never stored, a 5-minute window, delivery-ID dedupe, one uniform 401 for every failure
- **AI layer**: Anthropic adapter (`claude-opus-5-5`, structured outputs, no tools, server-side refusal fallback) and a deterministic mock. Untrusted content goes in as data, never as instructions. Five prompt-injection fixtures are tested. Invalid output is retried, then the deterministic fallback answers, and its use is marked in the timeline.
- **Operations**:
  - dashboard: success and failure rates, approvals waiting, duration, LLM calls, tokens, cost when a price is configured, fallback rate
  - admin audit log
  - redacting JSON logs
  - a retention purge command that scrubs content and keeps metadata
  - token-protected Prometheus `/metrics`
- **Multi-tenant**: two seeded organizations. Every query is scoped to the caller's organization, and another tenant's objects return 404. Roles are `admin`, `editor`, `approver` and `viewer`, re-read on every request.

| Layer | Who decides | Example |
|---|---|---|
| AI reasoning | the model (or its deterministic fallback), schema-validated | "this invoice totals 1,235.50 USD" |
| Deterministic code | the engine | `when total >= 1000` → open a review ticket |
| Tool permission | the organization's scopes | `write:ticket` granted, `delete:files` not |
| Human approval | an approver | approve this exact ticket payload |

## Architecture

```
React SPA ──/api──► FastAPI ──► Postgres (definitions, runs, steps, approvals, ledger, audit, sandbox)
                                   ▲
                    Worker ────────┘  claims due runs (SKIP LOCKED), runs steps:
                      ├─ AI task  → LLM adapter (mock | Anthropic) → JSON schema → fallback
                      └─ tool     → scope check → approval gate → mock connector (exactly once)
```

More detail: [architecture](docs/architecture.md) · [API reference](docs/api.md) · [workflow model](docs/workflow-model.md) · [security and threat model](docs/security.md) · [data model](docs/data-model.md) · [requirements traceability](docs/requirements-traceability.md) · [case study](docs/case-study.md).

## Run it

### Option A: Docker (whole stack)

```bash
export JWT_SECRET=$(python -c "import secrets;print(secrets.token_hex(32))")
export WEBHOOK_MASTER_SECRET=$(python -c "import secrets;print(secrets.token_hex(32))")
export DEMO_PASSWORD=choose-a-demo-password
docker compose up --build        # Postgres, API, worker, web
# open http://localhost:8080 and sign in as editor@demo.local / $DEMO_PASSWORD
```

### Option B: local development

Requires Python 3.12, Node 22+ and PostgreSQL 16.

```bash
# backend
cd backend
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -c requirements.lock -e ".[dev,ai]"
cp .env.example .env                                # set DATABASE_URL, JWT_SECRET, DEMO_PASSWORD
python -m app.cli migrate && python -m app.cli seed
uvicorn app.main:app --reload                       # API on :8000
python -m app.cli worker                            # second terminal: the queue worker

# frontend (third terminal)
cd frontend
npm ci && npm run dev                               # http://localhost:5173
```

Demo users: `admin@`, `editor@`, `approver@`, `viewer@demo.local` (Northwind) and `admin@globex.local` (second tenant). All of them use `DEMO_PASSWORD`.

Other commands:

```bash
python -m app.cli webhook-secret northwind support-ticket-classification   # print a signing key
python -m app.cli purge --days 90 --dry-run                                # retention preview
python -m app.cli reset-db --yes                                           # drop, migrate, seed
```

To use Claude instead of the mock, set `LLM_PROVIDER=anthropic` and `ANTHROPIC_API_KEY`. That is a paid API. The adapter is tested through the real SDK with a mocked transport, but it **has not been run against the live API** in this project.

## Tests

| Suite | What it covers | Result (local) |
|---|---|---|
| Backend: pytest on Postgres | Definitions and publish checks, auth and tenancy, engine (approvals, retries, dead letter, idempotency, replay, limits, kill switch, triggers), LLM adapter and fallbacks, prompt injection, templates against golden outputs, webhooks, security sweep, retention, metrics | 201 passed; ruff and mypy strict clean |
| Frontend: vitest | Pages, role-based controls, approval rules, run form (idempotency key, validation errors) | 12 passed; oxlint and tsc clean |
| End-to-end: Playwright | Real API, worker and Postgres: template → run → AI extraction → two approvals → mock file and ticket → run report download → audit; reject path; dry run; mobile | 4 passed |

```bash
cd backend && TEST_DATABASE_URL=postgresql+psycopg://…/wfauto_test pytest
cd frontend && npm test
cd frontend && E2E_DATABASE_URL=postgresql+psycopg://…/wfauto_e2e npx playwright test   # wipes that database
```

CI (`.github/workflows/ci.yml`) runs all three. It also runs a migration round trip with `alembic check`, a Docker compose smoke test that starts a template run through nginx and waits for the worker to request approval, and a gitleaks scan of the full history.

## Limitations

- Connectors are mocks. There is no real email, CRM, ticketing or file integration, and no `live` mode.
- The rate limiter is in memory, so it works for a single API instance only.
- Workflows are linear. There are no loops and no parallel branches.
- **Live demo** on Render (free plan) with Neon Postgres: https://wf-automation-web.onrender.com (API with an embedded worker, static web). Verified 2026-12-17: site loads, API `/ready` reports ready, demo sign-in works. Free-plan services sleep when idle, so queued work pauses until the next request wakes the API.
- The live Anthropic API has not been called. No accuracy claims are made for real models.

## Troubleshooting

- `pip install` refuses the package: the backend needs Python 3.12 exactly (`requires-python = ">=3.12,<3.13"`).
- `connection refused` from the API or tests: check that PostgreSQL 16 is running and that `DATABASE_URL` (and `TEST_DATABASE_URL` for tests) point to it. The Docker option starts its own database.
- `DEMO_PASSWORD is not set (see .env.example)`: seeding needs `DEMO_PASSWORD` in `.env` or the environment.
- A run stays `queued`: the queue worker is a separate process (`python -m app.cli worker`); the Docker option starts it.
- The UI loads but every request fails: the Vite dev server proxies `/api` to `http://localhost:8000`. Start the API first, or set `API_PORT` if it runs on another port.

## Creator

Created and maintained by **Manikanth Olapuwar**: [LinkedIn](https://www.linkedin.com/in/manikanth-olapuwar-6aa813324)

Official repository: https://github.com/olapuwarmanikanth-dev/agentic-business-workflow-automation. © 2026 Manikanth Olapuwar. See the [license](LICENSE) for permitted use and redistribution, and [NOTICE](NOTICE) and [PROVENANCE.md](PROVENANCE.md) for attribution and how to check a copy's origin.

## License

MIT. See [LICENSE](LICENSE).
