# Workflow Model and Execution Semantics

## 1. Workflow definition (versioned JSON)

A workflow has many immutable **versions**. Exactly one version can be published at a time, and drafts are edited freely. Every definition is validated by a Pydantic model before it is saved. Publishing runs stricter checks: every reference must resolve, every tool must exist and be permitted, and every limit must be within the organization's caps.

```json
{
  "schema_version": "1.0",
  "name": "Inbound email triage",
  "description": "Classify an inbound email, open a ticket for billing issues, draft a reply.",
  "trigger": {"type": "manual"},
  "input_schema": "email_message",
  "permissions": ["compute", "write:ticket", "send:email"],
  "limits": {"max_run_seconds": 120, "max_llm_calls": 5, "max_tokens": 20000, "max_cost_usd": 0.10},
  "steps": [
    {
      "id": "classify",
      "kind": "agent",
      "task": "classify",
      "output_schema": "email_triage",
      "inputs": {"subject": "$.trigger.subject", "body": "$.trigger.body"},
      "fallback": "keyword_email_classifier",
      "retry": {"max_attempts": 3, "backoff_seconds": 2},
      "timeout_seconds": 30,
      "owner": "support-lead"
    },
    {
      "id": "open_ticket",
      "kind": "tool",
      "tool": "ticketing.create_ticket",
      "when": {"path": "$.steps.classify.output.category", "op": "in", "value": ["billing", "refund"]},
      "args": {"title": "$.steps.classify.output.summary", "priority": "$.steps.classify.output.priority",
               "customer_email": "$.trigger.from"}
    }
  ]
}
```

### Fields

| Field | Meaning |
|---|---|
| `trigger.type` | `manual`, `webhook`, `schedule` (`every_minutes`), `event` (for example `email.received` from the mock inbox) |
| `input_schema` | A named Pydantic schema the trigger payload must match. Payloads that fail it are rejected before a run is created |
| `permissions` | The permission scopes this workflow may use. Publishing fails if a step uses a tool outside them, or outside the organization's allowed scopes |
| `limits` | Per-run caps. The organization also has daily token and cost budgets and a concurrency cap |
| `steps[].kind` | `agent`: a bounded AI task that returns validated data. `tool`: a registered tool call |
| `steps[].when` | Optional guard (`eq`, `ne`, `in`, `not_in`, `gte`, `lte`, `exists`). If false, the step is `skipped`. A missing value (for example the output of a skipped step) makes `eq`, `in`, `gte`, `lte` and `exists` false and `ne` and `not_in` true |
| `steps[].inputs` / `args` | Values or references. A reference is `$.trigger.<path>` or `$.steps.<id>.output.<path>`, and may point only at earlier steps. There is no expression language and no `eval` |
| `retry` | `max_attempts` (1–5) and `backoff_seconds`, with exponential backoff and a cap. Only transient errors are retried |
| `timeout_seconds` | Per-attempt timeout. Exceeding it counts as a transient error |
| `owner` | The person accountable for the step; shown in the UI |
| `requires_approval` | Derived, not editable: true whenever the tool has a side effect. A definition cannot turn approval off |

## 2. Step kinds: what is AI and what is deterministic

| Layer | Who decides | Example |
|---|---|---|
| **AI reasoning** (`agent` step) | The LLM provider, or the deterministic mock | Classify an email; extract invoice fields; draft a reply; recommend a next action |
| **Validation** | Deterministic code | The output must parse into the task's Pydantic schema, or the attempt fails. A recommended tool must be in the step's `allowed_tools`, and its arguments must match that tool's schema |
| **Deterministic fallback** | Code | A keyword classifier or regex invoice parser runs when the provider is unavailable or keeps returning invalid output |
| **Tool execution** (`tool` step) | Code, through the tool registry | `ticketing.create_ticket`, with arguments checked against a strict schema and the permission scope |
| **Human approval** | A person with the `approver` role | Every side-effect tool waits for approve or reject, which shows the exact target, payload and evidence |

An agent never executes anything. It returns data. The `recommend` task can propose a tool and arguments, but the proposal is only used by a following `tool` step whose `tool` is `$.steps.<id>.output.tool` and whose `allowed_tools` list contains it. That step then goes through schema validation and approval like any other.

### Agent tasks and providers

| Task | Output schema | Deterministic fallback |
|---|---|---|
| `classify` | `email_triage` (category, priority, sentiment, queue, summary, confidence) | `keyword_email_classifier` |
| `extract` | `invoice_fields` | `regex_invoice_parser` |
| `summarize` | `summary` | `extractive_summary` |
| `draft` | `reply_draft` | `template_reply` |
| `route` | `route_decision` (queue, priority, reason) | `rule_router` |
| `recommend` | `next_action` (a proposal only) | `rule_next_action` |
| `score` | `lead_score` | `rule_lead_scorer` |
| `action_items` | `action_items` | `line_action_items` |
| `intake` | `document_intake` | `keyword_document_intake` |
| `report` | `weekly_report` | `template_weekly_report` |

- `LLM_PROVIDER=mock` (default) answers every task with its deterministic rule: no key, no network, reproducible golden outputs.
- `LLM_PROVIDER=anthropic` makes one Messages API call per attempt with a fixed system prompt per task, the inputs as a JSON document inside `<task_input>` tags, structured output constrained to the task schema (unsupported keywords are stripped and enforced by Pydantic instead), `effort: low`, server-side refusal fallbacks, and no tools. The adapter is tested through the real SDK with a mocked HTTP transport; it has not been run against the live API in this project.
- Every answer is validated by Pydantic. A rate limit, timeout, 5xx, refusal, truncated or schema-violating answer fails the attempt as a transient error. On the step's last attempt, a step with a `fallback` uses the deterministic rule instead, and the step run records `used_fallback` and the reason.
- Each attempt writes a `usage_records` row (provider, model, tokens, latency, fallback). Cost is recorded only when `LLM_INPUT_USD_PER_MTOK` and `LLM_OUTPUT_USD_PER_MTOK` are set; the daily cost budget therefore only applies when they are. The token budget always applies.
- Logs carry provider, model, task, latency and token counts. Task inputs are logged only with `LLM_LOG_CONTENT=true`, and then through the redacting formatter.

## 3. Run state machine

```mermaid
stateDiagram-v2
  [*] --> queued
  queued --> running: worker claims (SKIP LOCKED)
  running --> queued: retry scheduled (backoff)
  running --> waiting_approval: side-effect step reached
  waiting_approval --> queued: approved
  waiting_approval --> rejected: rejected
  running --> succeeded
  running --> failed: non-retryable error
  running --> dead_letter: retries exhausted
  queued --> cancelled
  running --> cancelled
  waiting_approval --> cancelled
  dead_letter --> [*]
```

Step-run states: `pending → running → succeeded | skipped | failed | dead_letter | cancelled`, plus `retry_scheduled` and `waiting_approval → approved → succeeded` or `→ rejected`.

## 4. Execution guarantees

- **Persistence.** Every step attempt writes a `step_runs` row with inputs, output, error, attempt number, timings and token usage before the worker moves on. A run can always be reconstructed from its rows.
- **Queue.** The worker claims runs with `SELECT … FOR UPDATE SKIP LOCKED` and holds a lease. A run whose lease expires (for example after a worker crash) is reclaimed. Completed steps are never executed again, because the worker resumes at the first step that has not succeeded.
- **Idempotency.**
  - A run created with an idempotency key, from the API or a webhook delivery ID, returns the existing run on duplicates.
  - Every side-effect tool call carries the key `run:<run_id>:step:<step_id>`, and connectors store it under a unique constraint.
  - Together these mean a retry or a reclaimed lease cannot send the same email twice.
- **Errors.**
  - Transient errors (timeout, provider unavailable, connector 5xx) are retried with backoff. When attempts run out, the step and the run go to `dead_letter`.
  - Non-retryable errors (schema violation, permission denied, invalid arguments) fail the run immediately, with a readable explanation.
- **Cancellation.** It is checked before each step and each attempt; a cancelled run never starts another step.
- **Replay.** A run can be replayed from a safe checkpoint: the last step before any side effect. Replay creates a new run that copies the verified outputs up to that step and executes the rest. Steps that already performed a side effect are never replayed.
- **Kill switch.** When `EXECUTION_PAUSED=true`, or an organization is paused, the worker claims nothing. Queued runs wait.

## 5. Integration modes

A run is started either as a **dry run** (`dry_run: true` on the trigger request) or normally. In a dry run every side-effect step records what it would do and nothing else, whatever the integration modes are. Otherwise each integration account (mock email, CRM, ticketing, file storage) decides, through its mode:

| Mode | Side-effect tool behaviour |
|---|---|
| `dry_run` (default for new accounts) | Nothing is executed. The step records the exact action it *would* take |
| `sandbox` | Approval is required. After approval the mock connector performs the action against its own sandbox tables (outbox, mock CRM, mock tickets) |
| `live` | Not implemented. No real email, CRM or payment connector exists in this project |

New integration accounts start in `dry_run`. The seeded *Northwind Demo* organization switches its email, ticketing and file connectors to `sandbox` so the approval flow can be demonstrated; its CRM stays in `dry_run`.

## 6. Triggers

| Trigger | How a run starts | Idempotency key |
|---|---|---|
| `manual` | `POST /api/v1/workflows/{id}/runs` by an editor or admin. Any published workflow can also be started manually | the optional `Idempotency-Key` header |
| `event` (`email.received`) | A message delivered to the mock inbox (`POST /api/v1/sandbox/inbox`) starts every active workflow with this trigger | `email:<message_id>` |
| `schedule` | The worker enqueues one run per `every_minutes` period | `schedule:<period number>` |
| `webhook` | `POST /api/v1/webhooks/{org_slug}/{workflow_key}` with headers `X-Webhook-Timestamp` (Unix seconds), `X-Webhook-Signature` (`sha256=` + hex HMAC-SHA256 of `<timestamp>.<raw body>`) and `X-Webhook-Delivery`. The body is the run input. 202 for a new run, 200 with `duplicate: true` for a repeated delivery ID | `webhook:<delivery id>` |

Signing a delivery (the key comes from `python -m app.cli webhook-secret northwind support-ticket-classification`):

```python
import hashlib, hmac, json, time
body = json.dumps(payload).encode()
ts = str(int(time.time()))
sig = "sha256=" + hmac.new(key.encode(), ts.encode() + b"." + body, hashlib.sha256).hexdigest()
headers = {"X-Webhook-Timestamp": ts, "X-Webhook-Signature": sig, "X-Webhook-Delivery": "evt-123",
           "Content-Type": "application/json"}
```

## 7. Retries of an approved action

An approved side effect that fails with a transient error is retried with backoff, with the same payload and idempotency key, up to the step's `max_attempts`; then the step and the run go to `dead_letter`. One approval covers all of those attempts. A replay creates a new run, and its side-effect steps need a new approval.
