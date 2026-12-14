import { useState } from "react";
import { Link } from "react-router-dom";
import { request } from "../api/client";
import type { Dashboard } from "../api/types";
import { ErrorState, Loading, StatusBadge } from "../components/States";
import { useAsync } from "../hooks/useAsync";

const pct = (v: number | null) => (v === null ? "—" : `${Math.round(v * 1000) / 10}%`);

function Stat({ label, value, hint }: { label: string; value: string | number; hint?: string }) {
  return (
    <div className="card stat">
      <div className="stat-value">{value}</div>
      <div className="stat-label">{label}</div>
      {hint && <div className="small muted">{hint}</div>}
    </div>
  );
}

export function DashboardPage() {
  const [days, setDays] = useState(7);
  const { data, error, loading, reload } = useAsync(
    () => request<Dashboard>(`/api/v1/dashboard?days=${days}`),
    [days],
  );
  const max = data ? Math.max(1, ...Object.values(data.runs_by_status)) : 1;

  return (
    <section className="page">
      <div className="row-between">
        <h1>Dashboard</h1>
        <label className="inline">
          Window
          <select value={days} onChange={(e) => setDays(Number(e.target.value))}>
            <option value={1}>Last 24 hours</option>
            <option value={7}>Last 7 days</option>
            <option value={30}>Last 30 days</option>
          </select>
        </label>
      </div>
      {error && <ErrorState message={error} onRetry={reload} />}
      {!data && loading && <Loading />}
      {data && (
        <>
          <div className="stats">
            <Stat label="Active workflows" value={data.active_workflows} hint={`${data.paused_workflows} paused`} />
            <Stat label="Runs" value={data.runs_total} />
            <Stat label="Success rate" value={pct(data.success_rate)} hint="of finished runs" />
            <Stat label="Failure rate" value={pct(data.failure_rate)} hint="failed or dead-lettered" />
            <Stat label="Waiting for approval" value={data.approvals_waiting} />
            <Stat
              label="Avg. duration"
              value={data.avg_duration_seconds === null ? "—" : `${data.avg_duration_seconds.toFixed(1)} s`}
              hint="succeeded runs, incl. approval wait"
            />
            <Stat label="LLM calls" value={data.llm_calls} hint={`provider: ${data.provider}`} />
            <Stat label="Tokens" value={data.tokens.toLocaleString()} />
            <Stat
              label="LLM cost"
              value={data.cost_usd === null ? "n/a" : `$${data.cost_usd.toFixed(4)}`}
              hint={data.cost_usd === null ? "no price configured (mock provider is free)" : undefined}
            />
            <Stat label="Fallback rate" value={pct(data.fallback_rate)} hint="deterministic fallback used" />
          </div>
          <div className="card">
            <h2>Runs by status</h2>
            {data.runs_total === 0 ? (
              <p className="muted">
                No runs yet. Start one from a <Link to="/templates">template</Link>.
              </p>
            ) : (
              <ul className="barlist">
                {Object.entries(data.runs_by_status).map(([status, n]) => (
                  <li key={status}>
                    <span className="barlist-label">
                      <Link to={`/runs?status=${status}`}>
                        <StatusBadge status={status} />
                      </Link>
                    </span>
                    <span className="barlist-track" aria-hidden="true">
                      <span className="barlist-bar" style={{ width: `${(n / max) * 100}%` }} />
                    </span>
                    <span className="barlist-value">{n}</span>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </>
      )}
    </section>
  );
}
