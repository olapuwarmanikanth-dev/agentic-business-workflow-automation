// Mirrors the backend response models in backend/app/api/schemas.py and insights.py.

export type Role = "admin" | "editor" | "approver" | "viewer";
type Json = Record<string, unknown>;

export interface Membership {
  organization_id: number;
  organization_name: string;
  role: Role;
}

export interface Me {
  id: number;
  email: string;
  full_name: string;
  organization_id: number;
  organization_name: string;
  role: Role;
  memberships: Membership[];
  /** Signed in through the read-only guest demo. */
  is_guest?: boolean;
}

export interface Token {
  access_token: string;
  expires_in: number;
  organization_id: number;
  role: Role;
}

export interface VersionSummary {
  version_no: number;
  state: string;
  definition_sha256: string;
  created_at: string;
  published_at: string | null;
}

export interface Step {
  position: number;
  step_id: string;
  kind: "agent" | "tool";
  tool_name: string | null;
  task: string | null;
  requires_approval: boolean;
}

export interface Version extends VersionSummary {
  workflow_id: number;
  definition: Json;
  steps: Step[];
}

export interface Workflow {
  id: number;
  key: string;
  name: string;
  description: string;
  template: string | null;
  status: "active" | "paused" | "archived";
  published_version_no: number | null;
  latest_version_no: number;
  created_at: string;
  updated_at: string;
}

export interface WorkflowDetail extends Workflow {
  versions: VersionSummary[];
}

export interface Template {
  key: string;
  name: string;
  description: string;
  trigger: { type: string } & Json;
  input_schema: string;
  steps: Json[];
  sample_input: Json;
}

export interface StepRun {
  id: number;
  step_id: string;
  position: number;
  attempt: number;
  status: string;
  inputs: Json | null;
  output: Json | null;
  error: string | null;
  error_kind: string | null;
  used_fallback: boolean;
  started_at: string;
  finished_at: string | null;
  duration_ms: number | null;
}

export interface Approval {
  id: number;
  run_id: number;
  workflow_id: number;
  workflow_name: string;
  step_id: string;
  tool_name: string;
  target: string;
  payload: Json;
  payload_sha256: string;
  evidence: Json;
  status: "pending" | "approved" | "rejected" | "cancelled";
  requested_at: string;
  decided_by: number | null;
  decided_at: string | null;
  reason: string | null;
}

export interface Run {
  id: number;
  workflow_id: number;
  workflow_name: string;
  version_no: number;
  status: string;
  trigger_type: string;
  mode: "dry_run" | "sandbox";
  idempotency_key: string | null;
  error: string | null;
  error_step_id: string | null;
  llm_calls: number;
  tokens_used: number;
  cost_usd: number;
  created_by: number | null;
  replay_of_run_id: number | null;
  replay_from_step: string | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
}

export interface RunDetail extends Run {
  input: Json;
  steps: StepRun[];
  approvals: Approval[];
}

export interface Page<T> {
  items: T[];
  total: number;
  page: number;
  page_size: number;
}

export interface Dashboard {
  days: number;
  active_workflows: number;
  paused_workflows: number;
  runs_total: number;
  runs_by_status: Record<string, number>;
  success_rate: number | null;
  failure_rate: number | null;
  approvals_waiting: number;
  avg_duration_seconds: number | null;
  llm_calls: number;
  tokens: number;
  cost_usd: number | null;
  fallback_rate: number | null;
  provider: string;
}

export interface AuditEvent {
  id: number;
  created_at: string;
  actor_email: string | null;
  action: string;
  entity_type: string;
  entity_id: string;
  details: Json;
}

export interface Integration {
  id: number;
  connector: string;
  name: string;
  mode: "dry_run" | "sandbox";
  credentials: Json[];
}

export interface OrgStatus {
  organization_id: number;
  name: string;
  paused: boolean;
  execution_paused_globally: boolean;
  allowed_scopes: string[];
  max_concurrent_runs: number;
  daily_token_budget: number;
  daily_cost_budget_usd: number;
}

export interface LlmStatus {
  provider: string;
  model: string;
  api_key_configured: boolean;
  deterministic_fallbacks: boolean;
  logs_prompt_content: boolean;
}

export type SandboxKind = "inbox" | "outbox" | "tickets" | "crm" | "refunds" | "files";
export type SandboxRow = Record<string, string | number | boolean | null>;
