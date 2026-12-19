# API reference

The REST API served by `backend/app` (FastAPI). Everything below was taken from the code: the endpoint list, request and response schemas come from the application's own OpenAPI document (`app.openapi()`), the role column from the route dependencies, and every example from a real run against a test database seeded with the synthetic demo data (`tests/api_fixtures.py`). Tokens in the examples are shortened.

Base URL: `http://localhost:8000` locally; behind the bundled nginx or the hosted frontend, the same paths under `/api/v1`. The API service itself also serves interactive docs at `/docs` and the schema at `/openapi.json` (these paths are not under `/api`, so the bundled frontend proxy does not forward them).

## Authentication

1. `POST /api/v1/auth/login` with `{"email", "password"}` (optional `organization_id`) returns a bearer token (HS256 JWT, 30 minutes by default).
2. Send it on every other call: `Authorization: Bearer <token>`.
3. The token names the user and the active organization only. The role is read from the membership on **every** request, so removing a member or changing a role takes effect at once. `POST /api/v1/auth/switch-org` returns a token for another organization the user belongs to.
4. Every query is filtered by the token's organization. Objects of another organization answer `404`, never `403`, so their existence is not revealed.

Roles: `admin` (everything), `editor` (build, publish and run workflows), `approver` (decide approvals), `viewer` (read only). A user cannot approve a run they started unless `ALLOW_SELF_APPROVAL=true`.

### Guest demo

When `GUEST_DEMO_ENABLED=true`, `POST /api/v1/auth/guest` (no body, no password) returns a token for the configured viewer account (`GUEST_DEMO_EMAIL`, default `viewer@demo.local`). The server refuses unless that account is a viewer in every organization. A guest token is refused with `403` on every method other than GET, HEAD and OPTIONS, before any route runs. `GET /api/v1/auth/guest` returns `{"enabled": true|false}`; `GET /api/v1/auth/me` reports `"is_guest": true`.

## Errors

Errors are JSON with a `detail` field.

| Status | When | Body |
|---|---|---|
| 401 | missing, expired or tampered token; bad sign-in; failed webhook signature | `{"detail": "Not authenticated"}` / `"Invalid credentials"` |
| 403 | role not allowed; guest token used for a write; approving your own run | `{"detail": "This action needs one of the roles: admin, editor"}` |
| 404 | not found **or** belongs to another organization | `{"detail": "Run not found"}` |
| 409 | state conflict (duplicate key, already published, already decided, workflow paused…) | `{"detail": "The approval is already approved"}` |
| 413 | webhook body too large | `{"detail": "…"}` |
| 422 | request validation (FastAPI/Pydantic list), or a definition that does not validate | `{"detail": [{"loc": […], "msg": "…"}]}` or `{"detail": {"message": "…", "errors": ["…"]}}` |
| 429 | rate limit (sign-in 5/min, guest sign-in 20/min, webhooks 120/min per client) | `{"detail": "Too many requests, try again later."}` + `Retry-After` |

Rate limits are per client address. With `TRUSTED_PROXY_HOPS=n` the address is the n-th `X-Forwarded-For` entry from the right, so forged entries a client adds on the left are ignored (`app/core/client_ip.py`, `docs/security.md`).

## Endpoints


### Health and auth

| Method | Path | Who | Parameters | Request body | Success | Specific errors |
|---|---|---|---|---|---|---|
| GET | `/health` | none | — | — | 200 object | — |
| GET | `/ready` | none | — | — | 200  | — |
| POST | `/api/v1/auth/login` | none (5/min per client) | — | `LoginIn` | 200 `TokenOut` | 401 invalid credentials · 429 too many attempts |
| GET | `/api/v1/auth/guest` | none | — | — | 200 object | — |
| POST | `/api/v1/auth/guest` | none (guest mode only; 20/min per client) | — | — | 200 `TokenOut` | 404 guest mode off · 503 guest account missing or not a viewer · 429 |
| POST | `/api/v1/auth/switch-org` | any member (bearer) | — | `SwitchOrgIn` | 200 `TokenOut` | 404 not a member of that organization |
| GET | `/api/v1/auth/me` | any member (bearer) | — | — | 200 `MeOut` | — |

### Workflows and versions

| Method | Path | Who | Parameters | Request body | Success | Specific errors |
|---|---|---|---|---|---|---|
| GET | `/api/v1/workflows` | any member (bearer) | `include_archived` (query) | — | 200 list of `WorkflowOut` | — |
| POST | `/api/v1/workflows` | admin, editor (bearer) | — | `WorkflowCreateIn` | 201 `WorkflowDetailOut` | 409 key already exists · 422 invalid definition |
| POST | `/api/v1/workflows/validate` | any member (bearer) | — | `DefinitionIn` | 200 `ValidationOut` | — |
| GET | `/api/v1/workflows/{workflow_id}` | any member (bearer) | `workflow_id` (path) | — | 200 `WorkflowDetailOut` | 404 |
| PATCH | `/api/v1/workflows/{workflow_id}` | admin, editor (bearer) | `workflow_id` (path) | `WorkflowUpdateIn` | 200 `WorkflowDetailOut` | 404 |
| POST | `/api/v1/workflows/{workflow_id}/pause` | admin, editor (bearer) | `workflow_id` (path) | — | 200 `WorkflowDetailOut` | 404 · 409 not allowed in the current status |
| POST | `/api/v1/workflows/{workflow_id}/resume` | admin, editor (bearer) | `workflow_id` (path) | — | 200 `WorkflowDetailOut` | 404 · 409 not allowed in the current status |
| POST | `/api/v1/workflows/{workflow_id}/archive` | admin, editor (bearer) | `workflow_id` (path) | — | 200 `WorkflowDetailOut` | 404 · 409 not allowed in the current status |
| POST | `/api/v1/workflows/{workflow_id}/clone` | admin, editor (bearer) | `workflow_id` (path) | `CloneIn` | 201 `WorkflowDetailOut` | 404 · 409 key already exists |
| GET | `/api/v1/workflows/{workflow_id}/versions/{version_no}` | any member (bearer) | `workflow_id` (path), `version_no` (path) | — | 200 `VersionOut` | 404 |
| PUT | `/api/v1/workflows/{workflow_id}/versions/{version_no}` | admin, editor (bearer) | `workflow_id` (path), `version_no` (path) | `DefinitionIn` | 200 `VersionOut` | 404 · 409 already published |
| POST | `/api/v1/workflows/{workflow_id}/versions` | admin, editor (bearer) | `workflow_id` (path) | `DefinitionIn` | 201 `VersionOut` | 404 · 422 invalid definition |
| POST | `/api/v1/workflows/{workflow_id}/versions/{version_no}/validate` | any member (bearer) | `workflow_id` (path), `version_no` (path) | — | 200 `ValidationOut` | 404 |
| POST | `/api/v1/workflows/{workflow_id}/versions/{version_no}/publish` | admin, editor (bearer) | `workflow_id` (path), `version_no` (path) | — | 200 `VersionOut` | 404 · 409 already published, or workflow archived · 422 definition does not validate (`detail.errors` lists why) |

### Templates

| Method | Path | Who | Parameters | Request body | Success | Specific errors |
|---|---|---|---|---|---|---|
| GET | `/api/v1/templates` | any member (bearer) | — | — | 200 list of `TemplateSummaryOut` | — |
| GET | `/api/v1/templates/{key}` | any member (bearer) | `key` (path) | — | 200 `TemplateOut` | 404 |
| POST | `/api/v1/templates/{key}/instantiate` | admin, editor (bearer) | `key` (path) | `InstantiateIn` | 201 `WorkflowDetailOut` | 404 unknown template · 409 key already exists |

### Runs and approvals

| Method | Path | Who | Parameters | Request body | Success | Specific errors |
|---|---|---|---|---|---|---|
| POST | `/api/v1/workflows/{workflow_id}/runs` | admin, editor (bearer) | `workflow_id` (path), `idempotency-key` (header) | `RunCreateIn` | 201 `RunDetailOut` | 404 · 409 no published version, or workflow not active · 422 input does not match the workflow's input schema |
| GET | `/api/v1/runs` | any member (bearer) | `workflow_id` (query), `status` (query), `page` (query), `page_size` (query) | — | 200 `RunPageOut` | 422 unknown status filter |
| GET | `/api/v1/runs/{run_id}` | any member (bearer) | `run_id` (path) | — | 200 `RunDetailOut` | 404 |
| GET | `/api/v1/runs/{run_id}/report` | any member (bearer) | `run_id` (path) | — | 200  | 404 |
| POST | `/api/v1/runs/{run_id}/cancel` | admin, editor (bearer) | `run_id` (path) | — | 200 `RunDetailOut` | 404 · 409 run already finished |
| POST | `/api/v1/runs/{run_id}/replay` | admin, editor (bearer) | `run_id` (path) | `ReplayIn` | 201 `RunDetailOut` | 404 · 409 run not finished, workflow not active, or an earlier step did not succeed · 422 unknown step |
| GET | `/api/v1/approvals` | any member (bearer) | `status` (query) | — | 200 list of `ApprovalOut` | 422 unknown status filter |
| GET | `/api/v1/approvals/{approval_id}` | any member (bearer) | `approval_id` (path) | — | 200 `ApprovalOut` | 404 |
| POST | `/api/v1/approvals/{approval_id}/approve` | admin, approver (bearer) | `approval_id` (path) | `DecisionIn` | 200 `ApprovalOut` | 404 · 409 already decided, or run not waiting · 403 you started this run (no self-approval unless enabled) |
| POST | `/api/v1/approvals/{approval_id}/reject` | admin, approver (bearer) | `approval_id` (path) | `RejectIn` | 200 `ApprovalOut` | 404 · 409 already decided, or run not waiting · 403 you started this run |

### Tools, organization, integrations and sandbox

| Method | Path | Who | Parameters | Request body | Success | Specific errors |
|---|---|---|---|---|---|---|
| GET | `/api/v1/tools` | any member (bearer) | — | — | 200 list of `ToolOut` | — |
| GET | `/api/v1/org` | any member (bearer) | — | — | 200 `OrgStatusOut` | — |
| POST | `/api/v1/org/pause` | admin (bearer) | — | — | 200 `OrgStatusOut` | — |
| POST | `/api/v1/org/resume` | admin (bearer) | — | — | 200 `OrgStatusOut` | — |
| GET | `/api/v1/llm` | any member (bearer) | — | — | 200 `LlmStatusOut` | — |
| GET | `/api/v1/integrations` | any member (bearer) | — | — | 200 list of `IntegrationOut` | — |
| PATCH | `/api/v1/integrations/{integration_id}` | admin (bearer) | `integration_id` (path) | `IntegrationModeIn` | 200 `IntegrationOut` | 404 |
| POST | `/api/v1/sandbox/inbox` | admin, editor (bearer) | — | `InboundEmailIn` | 201 `InboundEmailOut` | — |
| GET | `/api/v1/sandbox/{kind}` | any member (bearer) | `kind` (path) | — | 200 list of object | 404 |

### Dashboard and audit

| Method | Path | Who | Parameters | Request body | Success | Specific errors |
|---|---|---|---|---|---|---|
| GET | `/api/v1/dashboard` | any member (bearer) | `days` (query) | — | 200 `DashboardOut` | — |
| GET | `/api/v1/audit` | admin (bearer) | `action` (query), `entity_type` (query), `page` (query), `page_size` (query) | — | 200 `AuditPageOut` | — |

### Webhooks

| Method | Path | Who | Parameters | Request body | Success | Specific errors |
|---|---|---|---|---|---|---|
| POST | `/api/v1/webhooks/{org_slug}/{workflow_key}` | HMAC signature (no bearer token; 120/min per client) | `org_slug` (path), `workflow_key` (path), `x-webhook-timestamp` (header), `x-webhook-signature` (header), `x-webhook-delivery` (header) | — | 202 `WebhookOut` | 401 (same answer for any authentication failure) · 409 workflow not webhook-triggered · 413 body too large · 422 body not a JSON object |

Also served but not in the OpenAPI document: `GET /metrics` (Prometheus text). It answers `404` unless `METRICS_TOKEN` is set, and then requires `Authorization: Bearer <METRICS_TOKEN>`.

### Webhook signature

`POST /api/v1/webhooks/{org_slug}/{workflow_key}` starts a run of a workflow whose trigger is `webhook`. Required headers:

| Header | Value |
|---|---|
| `X-Webhook-Timestamp` | Unix seconds; rejected outside `WEBHOOK_TOLERANCE_SECONDS` |
| `X-Webhook-Signature` | `sha256=` + hex HMAC-SHA256 of `<timestamp>.<raw body>` with the workflow's signing key. The key is `HMAC-SHA256(WEBHOOK_MASTER_SECRET, "wf-webhook:v1:<org_slug>:<workflow_key>")`; see `app/services/webhooks.py`, which provides `signing_key()` and `sign()` |
| `X-Webhook-Delivery` | sender's unique delivery id; a repeated id returns the existing run (`200`, `"duplicate": true`) instead of starting another |

A new delivery returns `202` with `{"run_id", "status", "duplicate": false}`. Every authentication failure gets the same `401`, so the endpoint does not reveal which organizations or workflows exist.

## Examples

Captured from a real run (synthetic data, mock connectors, mock AI provider).

#### Sign in

```bash
curl -X POST http://localhost:8000/api/v1/auth/login -H 'Content-Type: application/json' -d '{"email": "editor@demo.local", "password": "<DEMO_PASSWORD>"}'
```

Response `200`:

```json
{
  "access_token": "eyJhbGciOi…",
  "token_type": "bearer",
  "expires_in": 1800,
  "organization_id": 1,
  "role": "editor"
}
```

#### Who am I

```bash
curl -X GET -H 'Authorization: Bearer <token>' http://localhost:8000/api/v1/auth/me
```

Response `200`:

```json
{
  "id": 2,
  "email": "editor@demo.local",
  "full_name": "Demo Editor",
  "organization_id": 1,
  "organization_name": "Northwind Demo",
  "role": "editor",
  "memberships": [
    {
      "organization_id": 1,
      "organization_name": "Northwind Demo",
      "role": "editor"
    }
  ],
  "is_guest": false
}
```

#### List templates

Six templates ship with the project; the list is shortened to the first.

```bash
curl -X GET -H 'Authorization: Bearer <token>' http://localhost:8000/api/v1/templates
```

Response `200`:

```json
[
  {
    "key": "document-intake",
    "name": "Document intake",
    "description": "Classify an uploaded document, store it, and open a review ticket for contracts or docu…",
    "trigger": {
      "type": "manual"
    },
    "input_schema": "document_upload",
    "steps": [
      {
        "id": "classify_doc",
        "kind": "agent",
        "task": "intake",
        "tool": null
      },
      "…"
    ],
    "sample_input": {
      "document_name": "services-agreement-contoso.txt",
      "submitted_by": "legal.ops@example.com",
      "content": "Master Services Agreement\nThis agreement is made between Northwind Traders and Contoso …"
    }
  },
  "…"
]
```

#### Create a workflow from a template

Requires `admin` or `editor`. The new workflow's first version is published.

```bash
curl -X POST -H 'Authorization: Bearer <token>' http://localhost:8000/api/v1/templates/inbound-email-triage/instantiate -H 'Content-Type: application/json' -d '{}'
```

Response `201`:

```json
{
  "id": 1,
  "key": "inbound-email-triage",
  "name": "Inbound email triage",
  "description": "Classify each inbound email, open a ticket for billing, refund, technical and account i…",
  "template": "inbound-email-triage",
  "status": "active",
  "published_version_no": 1,
  "latest_version_no": 1,
  "created_at": "2026-12-18T18:00:59.925113Z",
  "updated_at": "2026-12-18T18:00:59.965558Z",
  "versions": [
    {
      "version_no": 1,
      "state": "published",
      "definition_sha256": "7a569f1a69f38cbb2dd087ac1c87c6ae2f203173a41d9a7875eaa57fc580aed9",
      "created_at": "2026-12-18T23:30:59.938654+05:30",
      "published_at": "2026-12-18T18:00:59.965558Z"
    }
  ]
}
```

#### Start a run

`Idempotency-Key` makes retries safe: the same key returns the same run.

```bash
curl -X POST -H 'Authorization: Bearer <token>' -H 'Idempotency-Key: demo-run-1' http://localhost:8000/api/v1/workflows/1/runs -H 'Content-Type: application/json' -d @run.json
```

`run.json`:

```json
{
  "input": {
    "from": "dana.lee@example.com",
    "subject": "Charged twice for invoice INV-2026-0042",
    "body": "Hello, I was charged twice for my December invoice INV-2026-0042. This is the third time this has happened and it is unacceptable. Please fix the payment and refund the duplicate charge."
  },
  "dry_run": false
}
```

Response `201`:

```json
{
  "id": 1,
  "workflow_id": 1,
  "workflow_name": "Inbound email triage",
  "version_no": 1,
  "status": "queued",
  "trigger_type": "manual",
  "mode": "sandbox",
  "idempotency_key": "demo-run-1",
  "error": null,
  "error_step_id": null,
  "llm_calls": 0,
  "tokens_used": 0,
  "…": "…"
}
```

#### Read a run waiting for approval

The worker ran the AI classification step and stopped before the side effect: nothing is sent until a person approves the exact payload shown in the approval.

```bash
curl -X GET -H 'Authorization: Bearer <token>' http://localhost:8000/api/v1/runs/1
```

Response `200`:

```json
{
  "id": 1,
  "workflow_id": 1,
  "workflow_name": "Inbound email triage",
  "version_no": 1,
  "status": "waiting_approval",
  "trigger_type": "manual",
  "mode": "sandbox",
  "idempotency_key": "demo-run-1",
  "error": null,
  "error_step_id": null,
  "llm_calls": 1,
  "tokens_used": 0,
  "…": "…"
}
```

#### Pending approvals

```bash
curl -X GET -H 'Authorization: Bearer <token>' http://localhost:8000/api/v1/approvals
```

Response `200`:

```json
[
  {
    "id": 1,
    "run_id": 1,
    "workflow_id": 1,
    "workflow_name": "Inbound email triage",
    "step_id": "open_ticket",
    "tool_name": "ticketing.create_ticket",
    "target": "billing",
    "payload": {
      "queue": "billing",
      "title": "Billing request: Charged twice for invoice INV-2026-0042",
      "priority": "high",
      "description": "Hello, I was charged twice for my December invoice INV-2026-0042. This is the third tim…",
      "customer_email": "dana.lee@example.com"
    },
    "payload_sha256": "440553cee331fe76284266bcc582e55114ebf54897c90767423cd4215cf843c6",
    "evidence": {
      "trigger": {
        "body": "Hello, I was charged twice for my December invoice INV-2026-0042. This is the third time this has happened and it is unacceptable. Please fix the payment and refund the duplicate charge.",
        "from": "dana.lee@example.com",
        "subject": "Charged twice for invoice INV-2026-0042"
      },
      "agent_outputs": {
        "classify": "{…}"
      }
    },
    "status": "pending",
    "requested_at": "2026-12-18T23:31:00.193958+05:30",
    "…": "…"
  }
]
```

#### Approve

Requires `admin` or `approver`, and not the user who started the run. After this approval the ticket is created (once); this template then asks for a second approval before the reply email is sent, so the run waits again.

```bash
curl -X POST -H 'Authorization: Bearer <token>' http://localhost:8000/api/v1/approvals/1/approve -H 'Content-Type: application/json' -d '{"reason": "looks right"}'
```

Response `200`:

```json
{
  "id": 1,
  "run_id": 1,
  "workflow_id": 1,
  "workflow_name": "Inbound email triage",
  "step_id": "open_ticket",
  "tool_name": "ticketing.create_ticket",
  "target": "billing",
  "payload": {
    "queue": "billing",
    "title": "Billing request: Charged twice for invoice INV-2026-0042",
    "priority": "high",
    "description": "Hello, I was charged twice for my December invoice INV-2026-0042. This is the third tim…",
    "customer_email": "dana.lee@example.com"
  },
  "payload_sha256": "440553cee331fe76284266bcc582e55114ebf54897c90767423cd4215cf843c6",
  "evidence": {
    "trigger": {
      "body": "Hello, I was charged twice for my December invoice INV-2026-0042. This is the third tim…",
      "from": "dana.lee@example.com",
      "subject": "Charged twice for invoice INV-2026-0042"
    },
    "agent_outputs": {
      "classify": {
        "output": "{…}",
        "used_fallback": false
      }
    }
  },
  "status": "approved",
  "requested_at": "2026-12-18T23:31:00.193958+05:30",
  "…": "…"
}
```

#### Validate a definition without saving it

```bash
curl -X POST -H 'Authorization: Bearer <token>' http://localhost:8000/api/v1/workflows/validate -H 'Content-Type: application/json' -d '{"definition": {"steps": []}}'
```

Response `200`:

```json
{
  "valid": false,
  "errors": [
    "name: Field required",
    "…"
  ]
}
```

#### AI provider status

```bash
curl -X GET -H 'Authorization: Bearer <token>' http://localhost:8000/api/v1/llm
```

Response `200`:

```json
{
  "provider": "mock",
  "model": "deterministic-v1",
  "api_key_configured": false,
  "deterministic_fallbacks": true,
  "logs_prompt_content": false
}
```

#### Error: role not allowed

```bash
curl -X POST -H 'Authorization: Bearer <token>' http://localhost:8000/api/v1/workflows -H 'Content-Type: application/json' -d '{"key": "x-y", "name": "X", "definition": {}}'
```

Response `403`:

```json
{
  "detail": "This action needs one of the roles: admin, editor"
}
```

#### Error: approving twice

```bash
curl -X POST -H 'Authorization: Bearer <token>' http://localhost:8000/api/v1/approvals/1/approve -H 'Content-Type: application/json' -d '{"reason": "looks right"}'
```

Response `409`:

```json
{
  "detail": "The approval is already approved"
}
```

#### Error: request validation

```bash
curl -X POST -H 'Authorization: Bearer <token>' http://localhost:8000/api/v1/workflows -H 'Content-Type: application/json' -d '{"key": "Bad Key"}'
```

Response `422`:

```json
{
  "detail": [
    {
      "type": "string_pattern_mismatch",
      "loc": [
        "body",
        "…"
      ],
      "msg": "String should match pattern '^[a-z][a-z0-9-]{1,59}$'",
      "input": "Bad Key",
      "ctx": {
        "pattern": "^[a-z][a-z0-9-]{1,59}$"
      }
    },
    "…"
  ]
}
```

#### Error: too many sign-in attempts

After 5 failed sign-ins from one client within a minute.

```bash
curl -X POST http://localhost:8000/api/v1/auth/login -H 'Content-Type: application/json' -d '{"email": "x@example.com", "password": "nope"}'
```

Response `429`:

```json
{
  "detail": "Too many requests, try again later."
}
```

## Limitations

- Every connector (email, CRM, ticketing, storage) is a mock backed by sandbox tables; there is no `live` integration mode. `PATCH /api/v1/integrations/{id}` switches between `sandbox` and `dry_run` only.
- The default AI provider is a deterministic mock. The Anthropic adapter (`LLM_PROVIDER=anthropic`) is tested through the SDK with a fake transport and has not been run against the live API in this project.
- Rate limits and the run queue's in-process worker suit a single API instance; several instances need a shared limiter.
- No pagination on `GET /api/v1/workflows`, `/templates`, `/approvals` and `/tools` (small, per-organization lists); `/runs` and `/audit` are paginated (`page`, `page_size`).
- There is no API versioning policy beyond the `/api/v1` prefix.

## Schemas

Generated from the OpenAPI components. `*` marks a required field.

- **ApprovalOut**: `id`*: integer; `run_id`*: integer; `workflow_id`*: integer; `workflow_name`*: string; `step_id`*: string; `tool_name`*: string; `target`*: string; `payload`*: object; `payload_sha256`*: string; `evidence`*: object; `status`*: string; `requested_at`*: string; `decided_by`*: one of integer, null; `decided_at`*: one of string, null; `reason`*: one of string, null
- **AuditOut**: `id`*: integer; `created_at`*: string; `actor_email`*: one of string, null; `action`*: string; `entity_type`*: string; `entity_id`*: string; `details`*: object
- **AuditPageOut**: `items`*: list of `AuditOut`; `total`*: integer; `page`*: integer; `page_size`*: integer
- **CloneIn**: `key`*: string; `name`*: string; `version_no`: one of integer, null
- **DashboardOut**: `days`*: integer; `active_workflows`*: integer; `paused_workflows`*: integer; `runs_total`*: integer; `runs_by_status`*: object; `success_rate`*: one of number, null; `failure_rate`*: one of number, null; `approvals_waiting`*: integer; `avg_duration_seconds`*: one of number, null; `llm_calls`*: integer; `tokens`*: integer; `cost_usd`*: one of number, null; `fallback_rate`*: one of number, null; `provider`*: string
- **DecisionIn**: `reason`: one of string, null
- **DefinitionIn**: `definition`*: object
- **InboundEmailIn**: `from`*: string; `to`: string; `subject`*: string; `body`*: string
- **InboundEmailOut**: `message_id`*: integer; `run_ids`*: list of integer
- **InstantiateIn**: `key`: one of string, null; `name`: one of string, null; `publish`: boolean
- **IntegrationModeIn**: `mode`*: one of `dry_run`, `sandbox`
- **IntegrationOut**: `id`*: integer; `connector`*: string; `name`*: string; `mode`*: string; `credentials`*: list of object
- **LlmStatusOut**: `provider`*: string; `model`*: string; `api_key_configured`*: boolean; `deterministic_fallbacks`*: boolean; `logs_prompt_content`*: boolean
- **LoginIn**: `email`*: string; `password`*: string; `organization_id`: one of integer, null
- **MeOut**: `id`*: integer; `email`*: string; `full_name`*: string; `organization_id`*: integer; `organization_name`*: string; `role`*: string; `memberships`*: list of `OrgMembershipOut`; `is_guest`: boolean
- **OrgMembershipOut**: `organization_id`*: integer; `organization_name`*: string; `role`*: string
- **OrgStatusOut**: `organization_id`*: integer; `name`*: string; `paused`*: boolean; `execution_paused_globally`*: boolean; `allowed_scopes`*: list of string; `max_concurrent_runs`*: integer; `daily_token_budget`*: integer; `daily_cost_budget_usd`*: number
- **RejectIn**: `reason`*: string
- **ReplayIn**: `from_step`: one of string, null
- **RunCreateIn**: `input`: object; `dry_run`: boolean
- **RunDetailOut**: `id`*: integer; `workflow_id`*: integer; `workflow_name`*: string; `version_no`*: integer; `status`*: string; `trigger_type`*: string; `mode`*: string; `idempotency_key`*: one of string, null; `error`*: one of string, null; `error_step_id`*: one of string, null; `llm_calls`*: integer; `tokens_used`*: integer; `cost_usd`*: number; `created_by`*: one of integer, null; `replay_of_run_id`*: one of integer, null; `replay_from_step`*: one of string, null; `created_at`*: string; `started_at`*: one of string, null; `finished_at`*: one of string, null; `input`*: object; `steps`*: list of `StepRunOut`; `approvals`*: list of `ApprovalOut`
- **RunOut**: `id`*: integer; `workflow_id`*: integer; `workflow_name`*: string; `version_no`*: integer; `status`*: string; `trigger_type`*: string; `mode`*: string; `idempotency_key`*: one of string, null; `error`*: one of string, null; `error_step_id`*: one of string, null; `llm_calls`*: integer; `tokens_used`*: integer; `cost_usd`*: number; `created_by`*: one of integer, null; `replay_of_run_id`*: one of integer, null; `replay_from_step`*: one of string, null; `created_at`*: string; `started_at`*: one of string, null; `finished_at`*: one of string, null
- **RunPageOut**: `items`*: list of `RunOut`; `total`*: integer; `page`*: integer; `page_size`*: integer
- **StepOut**: `position`*: integer; `step_id`*: string; `kind`*: string; `tool_name`*: one of string, null; `task`*: one of string, null; `requires_approval`*: boolean
- **StepRunOut**: `id`*: integer; `step_id`*: string; `position`*: integer; `attempt`*: integer; `status`*: string; `inputs`*: one of object, null; `output`*: one of object, null; `error`*: one of string, null; `error_kind`*: one of string, null; `used_fallback`*: boolean; `started_at`*: string; `finished_at`*: one of string, null; `duration_ms`*: one of integer, null
- **SwitchOrgIn**: `organization_id`*: integer
- **TemplateOut**: `key`*: string; `name`*: string; `description`*: string; `trigger`*: object; `input_schema`*: string; `steps`*: list of object; `sample_input`*: object; `definition`*: object; `expected`*: one of object, null
- **TemplateSummaryOut**: `key`*: string; `name`*: string; `description`*: string; `trigger`*: object; `input_schema`*: string; `steps`*: list of object; `sample_input`*: object
- **TokenOut**: `access_token`*: string; `token_type`: string; `expires_in`*: integer; `organization_id`*: integer; `role`*: string
- **ToolOut**: `name`*: string; `description`*: string; `scope`*: string; `side_effect`*: boolean; `requires_approval`*: boolean; `timeout_seconds`*: integer; `input_schema`*: object; `output_fields`*: list of string
- **ValidationOut**: `valid`*: boolean; `errors`*: list of string
- **VersionOut**: `version_no`*: integer; `state`*: string; `definition_sha256`*: string; `created_at`*: string; `published_at`*: one of string, null; `workflow_id`*: integer; `definition`*: object; `steps`*: list of `StepOut`
- **VersionSummaryOut**: `version_no`*: integer; `state`*: string; `definition_sha256`*: string; `created_at`*: string; `published_at`*: one of string, null
- **WebhookOut**: `run_id`*: integer; `status`*: string; `duplicate`*: boolean
- **WorkflowCreateIn**: `key`*: string; `name`*: string; `description`: string; `definition`*: object
- **WorkflowDetailOut**: `id`*: integer; `key`*: string; `name`*: string; `description`*: string; `template`*: one of string, null; `status`*: string; `published_version_no`*: one of integer, null; `latest_version_no`*: integer; `created_at`*: string; `updated_at`*: string; `versions`*: list of `VersionSummaryOut`
- **WorkflowOut**: `id`*: integer; `key`*: string; `name`*: string; `description`*: string; `template`*: one of string, null; `status`*: string; `published_version_no`*: one of integer, null; `latest_version_no`*: integer; `created_at`*: string; `updated_at`*: string
- **WorkflowUpdateIn**: `name`: one of string, null; `description`: one of string, null
