# Requirements Traceability Matrix — Project 2

Source: Portfolio Master Blueprint, Project 2 (Agentic Business Process Automation Platform) and the common standards.

Status values: `TODO`, `PARTIAL`, `DONE`, `BLOCKED`, `NOT IMPLEMENTED`. The Evidence column names real files and tests and is filled in only once they exist.

## A. Workflow builder and templates

| ID | Requirement | Phase | Evidence | Status |
|---|---|---|---|---|
| REQ-001 | Create workflows from templates: inbound email triage, invoice extraction, support-ticket classification, meeting action items, document intake, weekly report | 3 | | TODO |
| REQ-002 | Each step declares inputs, outputs, condition, retry policy, timeout, owner and approval requirement | 2 | | TODO |
| REQ-003 | Visual workflow view; run history with each step's status and duration | 5 | | TODO |
| REQ-004 | Versioning, draft/published state, cloning, pause/resume, manual trigger | 2 | | TODO |

## B. Agent runtime

| ID | Requirement | Phase | Evidence | Status |
|---|---|---|---|---|
| REQ-005 | The planner only proposes; execution happens through registered tools with strict schemas | 4 | | TODO |
| REQ-006 | Tool registry: name, description, JSON input schema, permission scope, timeout | 3 | | TODO |
| REQ-007 | Bounded tasks: classify, extract, summarize, draft, route, recommend | 4 | | TODO |
| REQ-008 | Model outputs validated with Pydantic; malformed or out-of-scope tool arguments rejected | 4 | | TODO |
| REQ-009 | Persisted state between steps; idempotency keys; retry with backoff; dead-letter status; cancellation | 3 | | TODO |
| REQ-010 | Deterministic non-LLM fallback for critical parsing and routing | 4 | | TODO |

## C. Human approval and safety

| ID | Requirement | Phase | Evidence | Status |
|---|---|---|---|---|
| REQ-011 | Approval required before sending email, changing customer records, refunds, deleting data or any external side effect | 3 | | TODO |
| REQ-012 | Approval view shows the proposed action, exact target, data to be sent, source evidence, approve/reject | 5 | | TODO |
| REQ-013 | Dry-run mode and a complete audit trail; integrations default to sandbox/mock | 3 | | TODO |
| REQ-014 | Email, document and web content treated as untrusted; embedded instructions ignored | 4 | | TODO |
| REQ-015 | No unrestricted shell, arbitrary SQL, arbitrary URL fetch or code execution by agents | 3 | | TODO |

## D. Integrations and operations

| ID | Requirement | Phase | Evidence | Status |
|---|---|---|---|---|
| REQ-016 | Mock connectors: email inbox, CRM, ticketing, file storage; real connectors only with explicit configuration | 3 | | TODO |
| REQ-017 | Triggers: webhook (signature-verified), scheduled, manual, event | 3/6 | | TODO |
| REQ-018 | Dashboard: active workflows, success/failure rate, approvals waiting, average duration, token/API usage and cost where the provider reports it | 5 | | TODO |
| REQ-019 | Per-workflow logs, replay from safe checkpoints, exportable run reports | 3/5 | | TODO |
| REQ-020 | Secrets only via environment variables or a secret manager; never shown in the UI | 2 | | TODO |

## Data model and API

| ID | Requirement | Phase | Evidence | Status |
|---|---|---|---|---|
| REQ-021 | Tables: users, organizations, memberships, workflows, workflow_versions, workflow_steps, workflow_runs, step_runs, tool_registry, approvals, integration_accounts, credentials_metadata, audit_events, usage_records | 2 | | TODO |
| REQ-022 | Workflow definitions stored as versioned, schema-validated JSON; execution state and events in relational tables | 2 | | TODO |
| REQ-023 | No raw secrets in application tables; only references and metadata | 2 | | TODO |
| REQ-024 | Endpoints: POST /workflows, /workflows/{id}/publish, /workflows/{id}/runs; GET /runs/{id}; POST /approvals/{id}/decision, /runs/{id}/cancel, /webhooks/{workflow_key}; GET /metrics | 2–6 | | TODO |
| REQ-025 | LLM calls through provider adapters; provider, model and latency logged, prompt content not logged by default | 4 | | TODO |

## Security, reliability, responsible use

| ID | Requirement | Phase | Evidence | Status |
|---|---|---|---|---|
| REQ-026 | Multi-tenant isolation on every query and object lookup; role-based permissions | 2 | | TODO |
| REQ-027 | Human approval for side effects; dry-run default for new integrations | 3 | | TODO |
| REQ-028 | Prompt-injection defences: content is data, not policy; allowlisted tool schemas; least privilege | 4 | | TODO |
| REQ-029 | Cost, token, time, retry and concurrency limits per workflow and organization | 3/4 | | TODO |
| REQ-030 | PII and secrets redacted in logs; configurable retention and deletion | 6 | | TODO |
| REQ-031 | Emergency kill switch that pauses all execution | 3 | | TODO |

## Testing and quality gates

| ID | Requirement | Phase | Evidence | Status |
|---|---|---|---|---|
| REQ-032 | Unit tests: state transitions, schema validation, retries, idempotency, approval rules | 3 | | TODO |
| REQ-033 | Integration tests with mock LLM and mock services; no paid API in CI | 4 | | TODO |
| REQ-034 | Security tests: tenant isolation, unauthorized tool calls, prompt injection, webhook signatures | 6 | | TODO |
| REQ-035 | Failure tests: timeout, provider unavailable, malformed LLM output, duplicate webhook, cancelled run | 3/4 | | TODO |
| REQ-036 | End-to-end: trigger → extract → approval → mock action → audit log | 5 | | TODO |

## Definition of done and presentation

| ID | Requirement | Phase | Evidence | Status |
|---|---|---|---|---|
| REQ-037 | A user can create, publish and run a template workflow locally | 5 | | TODO |
| REQ-038 | Every run has a reproducible step timeline, inputs/outputs, status and error explanation | 3/5 | | TODO |
| REQ-039 | No external side effect without approval; retries never duplicate actions | 3 | | TODO |
| REQ-040 | Mock-mode demo works without API keys; optional LLM provider configured securely | 4 | | TODO |
| REQ-041 | CI passes; README explains architecture, safety model, configuration and demo workflow | 7/8 | | TODO |
| REQ-042 | At least three ready-to-run templates with sample input and expected output | 3 | | TODO |
| REQ-043 | Sequence diagram for agent execution and a threat model | 1 | docs/architecture.md (sequence diagram), docs/security.md (threat model) | DONE |
| REQ-044 | Clear distinction between AI reasoning, deterministic code, tool permission and human approval | 1/5 | docs/workflow-model.md §2 (layer table); UI labels in Phase 5 | PARTIAL |
| REQ-045 | Sandbox demo deployed with seeded workflows; no live side effects | 7 | | TODO |
| REQ-046 | MIT LICENSE | 1 | LICENSE | DONE |
