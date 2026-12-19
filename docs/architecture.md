# Architecture

## Overview

```mermaid
flowchart LR
  UI[React + TypeScript SPA] -->|JSON, Bearer JWT| API[FastAPI]
  EXT[External system] -->|signed webhook| API
  API --> DB[(PostgreSQL 16<br/>definitions · runs · step runs<br/>approvals · audit · usage · job queue)]
  W[Worker<br/>deterministic executor] -->|claim with SKIP LOCKED| DB
  W --> REG[Tool registry<br/>strict schemas + scopes]
  REG --> CONN[Mock connectors<br/>email · CRM · ticketing · files]
  W --> LLM[LLM adapter<br/>mock or Anthropic]
```

There are two processes, the API and the worker, and both share one PostgreSQL database. Postgres also serves as the job queue, which keeps run state and queue state in the same transaction. The worker is a plain Python loop; there is no agent framework hiding control flow.

### Why Postgres as the queue (instead of Redis + Celery)

The blueprint suggests "Redis, Celery or equivalent". A `FOR UPDATE SKIP LOCKED` queue on the same database:

- gives exactly one claimant per run and transactional state updates (a run cannot be "done" in the queue but "running" in the DB)
- needs no extra service locally or in CI

The trade-off is throughput: it suits hundreds of runs per minute, not millions. That is documented as a limitation.

## Agent execution sequence

```mermaid
sequenceDiagram
  autonumber
  participant T as Trigger (manual / webhook / schedule / event)
  participant API as API
  participant DB as Postgres
  participant W as Worker
  participant L as LLM adapter
  participant R as Tool registry
  participant A as Approver
  participant C as Mock connector

  T->>API: start run (payload, idempotency key)
  API->>API: validate payload against the input schema
  API->>DB: insert workflow_run (queued) + audit
  W->>DB: claim run (SKIP LOCKED, lease)
  loop each step in order
    W->>DB: cancelled or paused? limits left?
    alt agent step
      W->>L: bounded task + untrusted content as JSON data
      L-->>W: JSON
      W->>W: validate against the output schema (else retry, then fallback)
    else tool step, read-only
      W->>R: validate args against the schema and scope
      R->>C: execute
    else tool step with a side effect
      W->>R: validate args against the schema and scope
      W->>DB: approval (proposed action, target, payload, evidence); run waiting_approval
      A->>API: approve
      API->>DB: run queued
      W->>R: execute with idempotency key run:step
      R->>C: perform once (deduplicated by key)
    end
    W->>DB: step_run row (inputs, output, timings, tokens) + audit
  end
  W->>DB: run succeeded / failed / dead_letter
```

## Components

| Path | Responsibility |
|---|---|
| `backend/app/api` | Routers, schemas, auth and tenant dependencies |
| `backend/app/workflows` | Definition models, reference resolver, guards, validation, templates |
| `backend/app/engine` | Worker loop, step executor, retries, idempotency, cancellation, replay, limits |
| `backend/app/tools` | Tool registry, permission scopes, tool argument schemas |
| `backend/app/connectors` | Mock email, CRM, ticketing and file-storage connectors (sandbox tables) |
| `backend/app/llm` | Provider adapter (mock and Anthropic), bounded task prompts, output schemas, deterministic fallbacks |
| `backend/app/core` | Config, security (JWT, argon2), rate limits, logging with redaction |
| `backend/app/services` | Workflow, run and approval services, audit, webhook signing (HMAC), retention |
| `frontend/src` | Dashboard, templates, workflow step view and run form, run timeline, approvals queue, connectors sandbox, organization settings, audit log |

## Technology choices

| Choice | Why |
|---|---|
| FastAPI + Pydantic v2 | Strict schemas are central here: definitions, payloads, LLM outputs and tool arguments are all validated |
| Postgres + SQLAlchemy 2 + Alembic | Relational execution state, JSONB for definitions and step I/O, and the job queue |
| Own state machine (not LangGraph) | Every transition is explicit, testable and visible in the run timeline |
| Provider adapter with a deterministic mock | The demo and CI need no API key; real providers are opt-in |
| React + TypeScript | Same stack as the rest of the portfolio |

---

Created and maintained by Manikanth Olapuwar. Official repository: https://github.com/olapuwarmanikanth-dev/agentic-business-workflow-automation. See [NOTICE](../NOTICE).
