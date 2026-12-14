import { useState } from "react";
import { post, request } from "../api/client";
import type { LlmStatus, OrgStatus } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { ErrorState, Loading, Notice } from "../components/States";
import { useAsync } from "../hooks/useAsync";

async function load() {
  const [org, llm] = await Promise.all([request<OrgStatus>("/api/v1/org"), request<LlmStatus>("/api/v1/llm")]);
  return { org, llm };
}

export function SettingsPage() {
  const { can } = useAuth();
  const [actionError, setActionError] = useState<string | null>(null);
  const { data, error, loading, reload } = useAsync(load, []);

  async function toggle(paused: boolean) {
    setActionError(null);
    try {
      await post(`/api/v1/org/${paused ? "resume" : "pause"}`);
      reload();
    } catch (e) {
      setActionError(e instanceof Error ? e.message : String(e));
    }
  }

  if (error) return <ErrorState message={error} onRetry={reload} />;
  if (!data && loading) return <Loading />;
  if (!data) return null;
  const { org, llm } = data;
  return (
    <section className="page">
      <h1>Organization</h1>
      {actionError && <Notice kind="warn">{actionError}</Notice>}
      <div className="grid-2">
        <div className="card">
          <h2>{org.name}</h2>
          {org.execution_paused_globally && (
            <Notice kind="warn">Execution is paused for the whole platform (EXECUTION_PAUSED).</Notice>
          )}
          <dl className="kv">
            <dt>Execution</dt>
            <dd>{org.paused ? <strong>Paused: no step runs until resumed</strong> : "Running"}</dd>
            <dt>Concurrent runs</dt>
            <dd>{org.max_concurrent_runs}</dd>
            <dt>Daily token budget</dt>
            <dd>{org.daily_token_budget.toLocaleString()}</dd>
            <dt>Daily cost budget</dt>
            <dd>${org.daily_cost_budget_usd.toFixed(2)}</dd>
            <dt>Allowed scopes</dt>
            <dd>
              {org.allowed_scopes.map((s) => (
                <code key={s} className="scope">
                  {s}
                </code>
              ))}
            </dd>
          </dl>
          {can("admin") && (
            <button type="button" className={`btn ${org.paused ? "btn-primary" : ""}`} onClick={() => void toggle(org.paused)}>
              {org.paused ? "Resume execution" : "Pause all execution (kill switch)"}
            </button>
          )}
        </div>
        <div className="card">
          <h2>AI provider</h2>
          <dl className="kv">
            <dt>Provider</dt>
            <dd>{llm.provider}</dd>
            <dt>Model</dt>
            <dd>
              <code>{llm.model}</code>
            </dd>
            <dt>API key configured</dt>
            <dd>{llm.api_key_configured ? "yes (never shown)" : "no"}</dd>
            <dt>Deterministic fallbacks</dt>
            <dd>{llm.deterministic_fallbacks ? "on" : "off"}</dd>
            <dt>Prompt content in logs</dt>
            <dd>{llm.logs_prompt_content ? "on (redacted)" : "off"}</dd>
          </dl>
          {llm.provider === "mock" && (
            <p className="small muted">
              The mock provider is deterministic and offline, so demos and tests need no paid API key.
            </p>
          )}
        </div>
      </div>
    </section>
  );
}
