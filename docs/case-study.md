# Case study: AI workflow automation that people can trust with side effects

## The problem

Operations teams spend hours on repetitive work: reading inbound email, pulling fields out of invoices, classifying tickets, writing up meeting actions, compiling weekly numbers. Language models do the reading and classifying well. The risky part is what comes next: sending the email, opening the ticket, issuing the refund.

An automation that lets a model trigger actions directly fails in three ways:

- a misread input
- a prompt injection hidden in an email
- a retry that sends the same refund twice

The goal was a platform where the model does the reading and people stay in control of every action, with a record that answers "who approved this, and what exactly did they approve?"

This project builds that platform end to end, with synthetic data and mock connectors only.

## Approach

**1. Separate four kinds of decision.**

| Kind of decision | Made by |
|---|---|
| AI reasoning | The model, or its deterministic fallback. It returns JSON that must match a schema |
| Deterministic logic | The engine: references to earlier outputs, `when` guards |
| Tool permission | The organization: scopes checked at publish time and again at run time |
| Human approval | An approver, deciding on the exact payload |

The UI shows this split: AI tasks and tools look different, approval gates are marked, and fallback outputs are labelled.

**2. The model never holds a tool.** Agent tasks are single structured-output calls with no tools. Untrusted content (email bodies, documents) goes in as a data field, never inside instructions. Even a "recommend next action" task can only name a tool from the step's allow-list, and that tool still goes through scopes and approval. The test suite has five prompt-injection fixtures: an "IGNORE ALL PREVIOUS INSTRUCTIONS" refund demand, a fake system block, a hidden HTML comment asking for a bcc, a role-play request and JSON smuggled into the body. It asserts that categories, routing and targets do not change.

**3. Approve the payload, not the intention.** When a side-effect step is reached, the engine resolves its arguments, validates them against the tool's strict schema and stores them with a SHA-256. The approver sees that payload next to its evidence: the trigger input and the AI outputs it came from. The tool later runs with exactly those bytes. A connector ledger keyed `run:<id>:step:<step>` has a unique constraint, so retries, worker crashes and replays cannot repeat a side effect. Tests cover each of these cases.

**4. Make execution boring and inspectable.**
- Runs live in Postgres and are claimed with `FOR UPDATE SKIP LOCKED` under a lease. There is no separate broker.
- Every state change is a conditional `UPDATE` checked against an explicit transition table.
- Every attempt is its own step row with inputs, output, error kind and duration.
- Transient errors back off and retry, then dead-letter.
- Replay starts from the failed step and reuses outputs that were verified.

**5. Fail closed at the edges.**
- Webhooks are HMAC-signed with a key derived per organization and workflow, which is never stored. Delivery IDs are deduplicated. Every authentication failure returns the same 401, so the endpoint does not reveal which organizations or workflows exist.
- Another tenant's objects return 404 on every endpoint. A test sweeps all of them.
- Limits on LLM calls, tokens, cost and run time stop a run before the next call.
- A kill switch pauses an organization or the whole platform.

## Decisions and trade-offs

| Decision | Why | Cost |
|---|---|---|
| Postgres queue instead of Redis or Celery | One datastore; queue state, run state and the ledger change in one transaction | Throughput is limited by the database. Fine for business workflows, not for millions of jobs |
| Own state machine instead of an agent framework | Every transition is explicit, tested and visible in the timeline | No branching or loops in v1 |
| Linear steps with guards | Easy to review and approve; no runaway loops | Complex flows need several workflows |
| Deterministic mock provider and fallbacks | Demo and CI need no key; outputs can be checked against golden files | The mock is not a model; no accuracy claims |
| Approval per side effect, on the exact payload | Clear accountability | More clicks. Batch approval would be a later feature |
| Retention scrubs content and keeps metadata | Dashboards, hashes, exactly-once keys and the audit trail survive | Purged runs cannot be replayed |
| In-memory rate limiter | Zero infrastructure | Single API instance only |

## Verification

| Check | Result |
|---|---|
| Backend tests | 201 passing on Postgres, mypy strict and ruff clean. They cover definitions, tenancy, engine, approvals, LLM adapter (real SDK over a mocked transport), prompt injection, golden template outputs, webhooks, security sweep and retention |
| Frontend tests | 12 vitest tests |
| End-to-end | 4 Playwright tests with the real API, worker and Postgres: template → run → extraction → two approvals → mock file and ticket → audit; rejection with no side effect; dry run; mobile. They also take the README screenshots |
| CI | Defined for all of the above, plus a migration round trip, a Docker compose smoke test and a gitleaks scan |

The requirement-by-requirement mapping is in [requirements-traceability.md](requirements-traceability.md). Anything not done is marked there rather than hidden. Most notably, the live Anthropic API was never called (paid; the adapter is tested only through a mocked transport), and the Render deployment is described but not run.

## What I would do next

- Real connectors (Gmail or Microsoft Graph, a ticketing system) behind the same scope and approval model, starting read-only.
- An evaluation set with labelled emails and invoices, so the model can be measured against the deterministic fallback before any accuracy claim.
- Branching and parallel steps, and batch approvals with per-item payload hashes.
- A shared rate limiter for multi-instance deployments, and run reports in PDF or CSV besides JSON.
