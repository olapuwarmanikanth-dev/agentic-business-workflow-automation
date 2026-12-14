# Data Model

All tenant tables carry `organization_id` and are queried through tenant-scoped helpers.

```mermaid
erDiagram
  organizations ||--o{ memberships : has
  users ||--o{ memberships : has
  organizations ||--o{ workflows : owns
  workflows ||--o{ workflow_versions : versions
  workflow_versions ||--o{ workflow_steps : "denormalised steps"
  workflow_versions ||--o{ workflow_runs : runs
  workflow_runs ||--o{ step_runs : steps
  step_runs ||--o| approvals : "side effect"
  organizations ||--o{ integration_accounts : connects
  integration_accounts ||--o{ credentials_metadata : "secret refs"
  organizations ||--o{ audit_events : logs
  workflow_runs ||--o{ usage_records : usage
  tool_registry ||--o{ workflow_steps : used_by
```

| Table | Key columns | Notes |
|---|---|---|
| organizations | id, name, slug, paused, allowed_scopes JSONB, max_concurrent_runs, daily_token_budget, daily_cost_budget_usd | `paused` is the per-org kill switch |
| users | id, email, full_name, password_hash, is_active | |
| memberships | user_id, organization_id, role | unique (user, org); role ∈ admin, editor, approver, viewer |
| workflows | id, organization_id, key, name, description, status (active/paused/archived), published_version_id, created_by | `key` is unique per org and used in webhook URLs |
| workflow_versions | id, workflow_id, version_no, state (draft/published/retired), definition JSONB, definition_sha256, created_by, published_by, published_at | immutable once published |
| workflow_steps | id, version_id, position, step_id, kind, tool_name, task, requires_approval | denormalised from the definition for queries and the visual view |
| workflow_runs | id, organization_id, workflow_id, version_id, status, trigger_type, input JSONB, idempotency_key, mode (dry_run/sandbox), error, next_run_at, lease_until, attempts_total, started_at, finished_at, created_by, replay_of_run_id | unique (workflow_id, idempotency_key) |
| step_runs | id, run_id, step_id, position, attempt, status, inputs JSONB, output JSONB, error, error_kind (transient/permanent), used_fallback, started_at, finished_at, duration_ms | unique (run_id, step_id, attempt) |
| tool_registry | name, description, scope, side_effect, input_schema JSONB, timeout_seconds | seeded from code; read-only through the API |
| approvals | id, organization_id, run_id, step_run_id, tool_name, target, payload JSONB, payload_sha256, evidence JSONB, status (pending/approved/rejected/expired), decided_by, decided_at, reason | |
| integration_accounts | id, organization_id, connector (email/crm/ticketing/files), name, mode (dry_run/sandbox), created_at | |
| credentials_metadata | id, integration_account_id, name, env_var, last_rotated_at | never a secret value |
| audit_events | id, organization_id, actor_id, action, entity_type, entity_id, details JSONB, created_at | append-only |
| usage_records | id, organization_id, run_id, step_run_id, provider, model, input_tokens, output_tokens, cost_usd (nullable), latency_ms, created_at | cost only when a price is configured |
| mock_* tables | mock_outbox, mock_tickets, mock_crm_contacts, mock_refunds, mock_files, mock_inbox | sandbox state for the connectors; each side-effect table has a unique `idempotency_key` |
