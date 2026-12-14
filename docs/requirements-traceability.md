# Requirements Traceability Matrix — Project 2

Source: Portfolio Master Blueprint, Project 2 (Agentic Business Process Automation Platform) and the common standards.

Status values: `TODO`, `PARTIAL`, `DONE`, `BLOCKED`, `NOT IMPLEMENTED`. The Evidence column names real files and tests and is filled in only once they exist.

## A. Workflow builder and templates

| ID | Requirement | Phase | Evidence | Status |
|---|---|---|---|---|
| REQ-001 | Create workflows from templates: inbound email triage, invoice extraction, support-ticket classification, meeting action items, document intake, weekly report | 3 | 6 templates in `backend/app/workflows/templates/*.json`, loader `app/workflows/library.py`, `POST /api/v1/templates/{key}/instantiate`; `tests/test_templates.py` | DONE |
| REQ-002 | Each step declares inputs, outputs, condition, retry policy, timeout, owner and approval requirement | 2 | `backend/app/workflows/definition.py` (`AgentStep`/`ToolStep`: inputs/args, `when`, `retry`, `timeout_seconds`, `owner`; `requires_approval` derived from the tool's side effect), `backend/app/workflows/schemas.py` (named output schemas); `tests/test_definition.py` | DONE |
| REQ-003 | Visual workflow view; run history with each step's status and duration | 5 | Workflow detail shows each step (AI task vs. tool, approval gate, condition, fallback) and versions; run timeline lists every attempt with status, duration, inputs/output (`frontend/src/pages/WorkflowDetailPage.tsx`, `RunDetailPage.tsx`); `frontend/src/test/pages.test.tsx` | DONE |
| REQ-004 | Versioning, draft/published state, cloning, pause/resume, manual trigger | 2 | `backend/app/services/workflows.py`, `backend/app/api/workflows.py` (versions, draft edit, publish with retire/rollback, clone, pause/resume/archive); `tests/test_workflows_api.py`; manual trigger `POST /api/v1/workflows/{id}/runs` (`tests/test_engine.py`) | DONE |

## B. Agent runtime

| ID | Requirement | Phase | Evidence | Status |
|---|---|---|---|---|
| REQ-005 | The planner only proposes; execution happens through registered tools with strict schemas | 4 | Agent steps return data only; `recommend` output is used only by a tool step with `allowed_tools`, strict args schema and approval (`backend/app/engine/executor.py`); `tests/test_llm.py::test_a_compromised_model_cannot_reach_tools_outside_the_whitelist`, `tests/test_engine.py::test_dynamic_tool_outside_whitelist_is_refused` | DONE |
| REQ-006 | Tool registry: name, description, JSON input schema, permission scope, timeout | 3 | `backend/app/tools/registry.py` (name, description, strict Pydantic args schema, scope, side_effect, timeout; mirrored to `tool_registry`), `GET /api/v1/tools`; `tests/test_workflows_api.py::test_tool_registry_has_no_arbitrary_execution_tools` | DONE |
| REQ-007 | Bounded tasks: classify, extract, summarize, draft, route, recommend | 4 | 10 bounded tasks incl. classify, extract, summarize, draft, route, recommend (`backend/app/workflows/schemas.py` `TASKS`, `backend/app/llm/prompts.py`); `tests/test_llm.py::test_every_task_has_a_working_mock_and_fallback` | DONE |
| REQ-008 | Model outputs validated with Pydantic; malformed or out-of-scope tool arguments rejected | 4 | `backend/app/llm/runner.py` validates every answer with the task's Pydantic model; tool args validated in the executor; `tests/test_llm.py::test_schema_violations_retry_then_fall_back`, `tests/test_engine.py::test_invalid_tool_arguments_fail_permanently` | DONE |
| REQ-009 | Persisted state between steps; idempotency keys; retry with backoff; dead-letter status; cancellation | 3 | `backend/app/engine/executor.py` (step_runs per attempt, resume at first unfinished step), `engine/queue.py` (SKIP LOCKED + lease), `engine/states.py`; `tests/test_engine.py`: retries with backoff, dead letter (agent and approved-action), idempotency key, lease expiry, cancel | DONE |
| REQ-010 | Deterministic non-LLM fallback for critical parsing and routing | 4 | `backend/app/llm/deterministic.py` (one rule per task), used on the last attempt; `tests/test_llm.py::test_engine_falls_back_when_provider_is_down`, `tests/test_engine.py::test_fallback_used_on_last_attempt` | DONE |

## C. Human approval and safety

| ID | Requirement | Phase | Evidence | Status |
|---|---|---|---|---|
| REQ-011 | Approval required before sending email, changing customer records, refunds, deleting data or any external side effect | 3 | Side-effect tools always stop at an `approvals` row; execution uses the approved payload and checks its SHA-256; `tests/test_engine.py::test_sandbox_run_waits_for_each_approval_then_acts_once`, `::test_tampered_approval_payload_is_refused`, `::test_rejection_stops_the_run_without_side_effects` | DONE |
| REQ-012 | Approval view shows the proposed action, exact target, data to be sent, source evidence, approve/reject | 5 | `frontend/src/components/ApprovalCard.tsx`: tool, target, exact payload, SHA-256, evidence, approve / reject with required reason; `pages.test.tsx` (approvals), `frontend/e2e/workflow.spec.ts` | DONE |
| REQ-013 | Dry-run mode and a complete audit trail; integrations default to sandbox/mock | 3 | Dry-run runs and `dry_run` integration mode record `would_execute` only; audit events for every run, approval and action; `tests/test_engine.py::test_dry_run_records_actions_without_approval`, `::test_audit_trail_for_a_full_run`; admin audit API and page (`backend/app/api/insights.py`, `frontend/src/pages/AuditPage.tsx`, `tests/test_insights.py`, E2E dry-run and audit checks) | DONE |
| REQ-014 | Email, document and web content treated as untrusted; embedded instructions ignored | 4 | Inputs sent only as JSON inside `<task_input>`; fixed system prompt says content is untrusted data; `tests/fixtures/prompt_injection.json` (5 cases); `tests/test_llm.py::test_request_shape_keeps_untrusted_content_out_of_instructions`, `::test_tag_breakout_attempt_stays_inside_the_json_string`, `::test_injected_instructions_do_not_change_routing_or_targets` | DONE |
| REQ-015 | No unrestricted shell, arbitrary SQL, arbitrary URL fetch or code execution by agents | 3 | No shell/SQL/fetch/exec tool exists; `compute.render_template` is `string.Template` substitution; dynamic tools limited by `allowed_tools`; `tests/test_engine.py::test_dynamic_tool_outside_whitelist_is_refused`, `tests/test_workflows_api.py::test_tool_registry_has_no_arbitrary_execution_tools` | DONE |

## D. Integrations and operations

| ID | Requirement | Phase | Evidence | Status |
|---|---|---|---|---|
| REQ-016 | Mock connectors: email inbox, CRM, ticketing, file storage; real connectors only with explicit configuration | 3 | `backend/app/connectors/mock.py` (inbox/outbox, CRM, tickets, refunds, files; exactly-once ledger); `live` mode does not exist (`IntegrationModeIn` accepts only dry_run/sandbox); `tests/test_engine.py::test_integrations_show_metadata_only` | DONE |
| REQ-017 | Triggers: webhook (signature-verified), scheduled, manual, event | 3/6 | Manual (`POST /workflows/{id}/runs`), event (`tests/test_engine.py::test_inbound_email_starts_event_workflows`), schedule (`::test_schedule_enqueues_once_per_period`), signed webhook (`backend/app/api/webhooks.py`, `tests/test_webhooks.py`) | DONE |
| REQ-018 | Dashboard: active workflows, success/failure rate, approvals waiting, average duration, token/API usage and cost where the provider reports it | 5 | `GET /api/v1/dashboard` (`backend/app/api/insights.py`; cost shown only when a price is configured, otherwise "n/a") and `frontend/src/pages/DashboardPage.tsx`; `tests/test_insights.py` | DONE |
| REQ-019 | Per-workflow logs, replay from safe checkpoints, exportable run reports | 3/5 | Run timeline per run; replay from the failed step reusing verified outputs (`tests/test_engine.py::test_replay_after_dead_letter_reuses_verified_outputs`, `::test_replay_never_repeats_a_side_effect`); JSON run report `GET /runs/{id}/report` with steps, approvals and audit events (`tests/test_insights.py::test_run_report_download`, E2E download check) | DONE |
| REQ-020 | Secrets only via environment variables or a secret manager; never shown in the UI | 2 | `backend/app/core/config.py` (secrets from env; production guard), `backend/.env.example`; `tests/test_platform.py::test_production_guard_rejects_default_or_short_secrets`; the UI shows only whether a key is configured (`/api/v1/llm`, `SettingsPage.tsx`) and credential metadata counts, never values | DONE |

## Data model and API

| ID | Requirement | Phase | Evidence | Status |
|---|---|---|---|---|
| REQ-021 | Tables: users, organizations, memberships, workflows, workflow_versions, workflow_steps, workflow_runs, step_runs, tool_registry, approvals, integration_accounts, credentials_metadata, audit_events, usage_records | 2 | `backend/app/db/models.py`, `backend/alembic/versions/0001_initial_schema.py`; `tests/test_platform.py::test_migration_matches_models_and_has_required_tables`, `::test_migration_downgrades_and_upgrades_cleanly` | DONE |
| REQ-022 | Workflow definitions stored as versioned, schema-validated JSON; execution state and events in relational tables | 2 | `workflow_versions.definition` (JSONB, validated by `WorkflowDefinition`, stored normalised with SHA-256); runs/steps/approvals/audit as relational tables in `backend/app/db/models.py`; `tests/test_workflows_api.py::test_create_stores_a_normalised_draft_with_steps` | DONE |
| REQ-023 | No raw secrets in application tables; only references and metadata | 2 | `credentials_metadata` holds only env-var names; passwords are argon2 hashes; `tests/test_platform.py::test_no_raw_secrets_in_application_tables` | DONE |
| REQ-024 | Endpoints: POST /workflows, /workflows/{id}/publish, /workflows/{id}/runs; GET /runs/{id}; POST /approvals/{id}/decision, /runs/{id}/cancel, /webhooks/{workflow_key}; GET /metrics | 2–6 | All exist, with three path differences: publish is `POST /workflows/{id}/versions/{n}/publish` (versioned); decisions are `POST /approvals/{id}/approve` and `/reject` (reject needs a reason); webhooks are `POST /webhooks/{org_slug}/{workflow_key}` because workflow keys are unique per organization. `GET /metrics` (`backend/app/api/metrics.py`, token-protected). Tests: test_workflows_api, test_engine, test_webhooks, test_security | DONE |
| REQ-025 | LLM calls through provider adapters; provider, model and latency logged, prompt content not logged by default | 4 | `backend/app/llm/anthropic_provider.py` and `MockProvider` behind one `Provider` interface; `llm call` log with provider, model, task, latency, tokens; content only with `LLM_LOG_CONTENT=true`; `tests/test_llm.py::test_prompt_content_is_not_logged_by_default`, `::test_engine_records_llm_usage_and_cost` | DONE |

## Security, reliability, responsible use

| ID | Requirement | Phase | Evidence | Status |
|---|---|---|---|---|
| REQ-026 | Multi-tenant isolation on every query and object lookup; role-based permissions | 2 | `backend/app/api/deps.py` (`Tenant`: org from token, role re-read from membership), org-filtered lookups returning 404; `tests/test_auth_tenancy.py` (cross-tenant 404 on every workflow endpoint, revoked membership, role downgrade, 403 per role); runs and approvals: `tests/test_engine.py::test_runs_and_approvals_are_tenant_scoped` | DONE |
| REQ-027 | Human approval for side effects; dry-run default for new integrations | 3 | Approvals for every side effect in sandbox mode; new integration accounts default to `dry_run`; `tests/test_engine.py` approval tests, `::test_integration_in_dry_run_mode_overrides_a_sandbox_run` | DONE |
| REQ-028 | Prompt-injection defences: content is data, not policy; allowlisted tool schemas; least privilege | 4 | Content is data, not policy (prompts.py); no tools for the model; strict allowlisted tool schemas; per-workflow and per-org scopes; `tests/test_llm.py` injection tests, `tests/test_engine.py::test_scope_revoked_after_publish_is_enforced_at_run_time` | DONE |
| REQ-029 | Cost, token, time, retry and concurrency limits per workflow and organization | 3/4 | Per-workflow limits validated against the organization budget at publish (`tests/test_definition.py::test_limits_must_fit_the_organization_budget`); run time limit, concurrency cap (`tests/test_engine.py::test_run_time_limit`, `::test_concurrency_cap`); per-run LLM-call and token caps stop the run before the next call (`tests/test_security.py::test_per_run_limits_stop_the_run`); retry cap via `max_attempts` (`test_engine.py::test_retries_exhausted_go_to_dead_letter`) | DONE |
| REQ-030 | PII and secrets redacted in logs; configurable retention and deletion | 6 | Redacting JSON logs (`tests/test_platform.py::test_redaction`, `::test_json_logs_redact_message_and_extras`), prompt content off by default (`tests/test_llm.py::test_prompt_content_is_not_logged_by_default`); retention purge command with `RETENTION_DAYS` (`backend/app/services/retention.py`, `tests/test_security.py::test_retention_*`) | DONE |
| REQ-031 | Emergency kill switch that pauses all execution | 3 | `EXECUTION_PAUSED` (global) and `POST /api/v1/org/pause` (per org) stop all claims; `tests/test_engine.py::test_global_kill_switch`, `::test_org_pause_is_admin_only_and_stops_claims` | DONE |

## Testing and quality gates

| ID | Requirement | Phase | Evidence | Status |
|---|---|---|---|---|
| REQ-032 | Unit tests: state transitions, schema validation, retries, idempotency, approval rules | 3 | `tests/test_engine.py` (state machine table, retries, dead letter, idempotency, approval rules, cancellation, replay), `tests/test_definition.py` (schema validation) | DONE |
| REQ-033 | Integration tests with mock LLM and mock services; no paid API in CI | 4 | All tests use the mock provider or the real SDK over `httpx2.MockTransport`; no network or paid API (`tests/test_llm.py`). CI sets `LLM_PROVIDER=mock` (`.github/workflows/ci.yml`); waiting for the first CI run on GitHub | PARTIAL |
| REQ-034 | Security tests: tenant isolation, unauthorized tool calls, prompt injection, webhook signatures | 6 | Tenant isolation sweep over every resource endpoint (`tests/test_security.py::test_other_tenant_gets_404_on_every_resource`, `tests/test_auth_tenancy.py`), unauthorized tools (`tests/test_definition.py::test_tool_scope_must_be_declared`, `::test_scope_must_be_allowed_by_the_organization`, `tests/test_engine.py::test_scope_revoked_after_publish_is_enforced_at_run_time`), prompt injection (`tests/test_llm.py`, 5 fixtures), webhook signatures (`tests/test_webhooks.py`) | DONE |
| REQ-035 | Failure tests: timeout, provider unavailable, malformed LLM output, duplicate webhook, cancelled run | 3/4 | Timeout, provider unavailable, malformed output (`tests/test_llm.py::test_provider_timeout_is_transient`, `::test_connection_error_is_unavailable`, `::test_schema_violations_retry_then_fall_back`), cancelled run (`tests/test_engine.py::test_cancel_queued_and_waiting_runs`), duplicate webhook (`tests/test_webhooks.py::test_duplicate_delivery_returns_the_same_run`) | DONE |
| REQ-036 | End-to-end: trigger → extract → approval → mock action → audit log | 5 | `frontend/e2e/workflow.spec.ts` (real API, worker and database): template → run → extract → two approvals → mock file and ticket → `action.executed` in the audit log; plus reject and dry-run paths. 4 Playwright tests passed locally | DONE |

## Definition of done and presentation

| ID | Requirement | Phase | Evidence | Status |
|---|---|---|---|---|
| REQ-037 | A user can create, publish and run a template workflow locally | 5 | Templates page → "Use template" (creates and publishes) → Run now; covered by the first E2E test | DONE |
| REQ-038 | Every run has a reproducible step timeline, inputs/outputs, status and error explanation | 3/5 | Step attempts with inputs, output, status, error kind and message (`StepRunOut`), shown on the run page; `tests/test_engine.py` timelines and `pages.test.tsx` (run detail) | DONE |
| REQ-039 | No external side effect without approval; retries never duplicate actions | 3 | Idempotency key `run:<id>:step:<step>` with a unique ledger; replay refuses to repeat side effects; `tests/test_engine.py::test_connector_actions_are_exactly_once`, `::test_transient_errors_are_retried_with_backoff`, `::test_lease_expiry_resumes_without_repeating_completed_steps`, `::test_replay_never_repeats_a_side_effect` | DONE |
| REQ-040 | Mock-mode demo works without API keys; optional LLM provider configured securely | 4 | `LLM_PROVIDER=mock` default needs no key; Anthropic key only from env (`ANTHROPIC_API_KEY`), never returned (`GET /api/v1/llm`); `tests/test_llm.py::test_llm_status_never_shows_the_key`. Live Anthropic call not verified (no key used in this project) | DONE |
| REQ-041 | CI passes; README explains architecture, safety model, configuration and demo workflow | 7/8 | README (architecture, safety model, configuration, demo, tests, limitations), docs/case-study.md, `.github/workflows/ci.yml` (backend, frontend, E2E, compose smoke test, gitleaks). Everything passes locally except the Docker and gitleaks jobs, which cannot run here; CI has not run on GitHub yet | PARTIAL |
| REQ-042 | At least three ready-to-run templates with sample input and expected output | 3 | All 6 templates have `sample_input` and a reviewed golden `expected` dry-run outcome; `tests/test_templates.py::test_golden_dry_run` | DONE |
| REQ-043 | Sequence diagram for agent execution and a threat model | 1 | docs/architecture.md (sequence diagram), docs/security.md (threat model) | DONE |
| REQ-044 | Clear distinction between AI reasoning, deterministic code, tool permission and human approval | 1/5 | docs/workflow-model.md §2 (layer table); UI labels AI tasks vs. tools, marks approval gates and deterministic fallbacks, and shows the exact payload a person approves | DONE |
| REQ-045 | Sandbox demo deployed with seeded workflows; no live side effects | 7 | `render.yaml` (API with embedded worker + static web, mock LLM, sandbox data only) and `compose.yaml`. Needs the owner's hosting accounts (Render, plus Postgres such as Neon), so not deployed | BLOCKED |
| REQ-046 | MIT LICENSE | 1 | LICENSE | DONE |
