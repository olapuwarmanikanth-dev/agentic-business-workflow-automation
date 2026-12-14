import { Link, useSearchParams } from "react-router-dom";
import { qs, request } from "../api/client";
import type { Page, Run } from "../api/types";
import { Empty, ErrorState, Loading, ModeBadge, StatusBadge } from "../components/States";
import { when } from "../format";
import { useAsync } from "../hooks/useAsync";

const STATUSES = ["queued", "running", "waiting_approval", "succeeded", "failed", "dead_letter", "cancelled", "rejected"];
const PAGE_SIZE = 25;

export function RunsPage() {
  const [params, setParams] = useSearchParams();
  const status = params.get("status") ?? "";
  const workflowId = params.get("workflow_id") ?? "";
  const page = Number(params.get("page") ?? "1") || 1;
  const { data, error, loading, reload } = useAsync(
    () =>
      request<Page<Run>>(
        `/api/v1/runs${qs({ status, workflow_id: workflowId, page, page_size: PAGE_SIZE })}`,
      ),
    [status, workflowId, page],
  );

  function set(key: string, value: string) {
    const next = new URLSearchParams(params);
    if (value) next.set(key, value);
    else next.delete(key);
    if (key !== "page") next.delete("page");
    setParams(next);
  }

  const pages = data ? Math.max(1, Math.ceil(data.total / PAGE_SIZE)) : 1;
  return (
    <section className="page">
      <div className="row-between">
        <h1>Runs</h1>
        <button type="button" className="btn" onClick={reload}>
          Refresh
        </button>
      </div>
      <div className="filters">
        <label>
          Status
          <select value={status} onChange={(e) => set("status", e.target.value)}>
            <option value="">All</option>
            {STATUSES.map((s) => (
              <option key={s} value={s}>
                {s.replaceAll("_", " ")}
              </option>
            ))}
          </select>
        </label>
        {workflowId && (
          <p className="inline">
            Workflow #{workflowId}
            <button type="button" className="link" onClick={() => set("workflow_id", "")}>
              clear
            </button>
          </p>
        )}
      </div>
      {error && <ErrorState message={error} onRetry={reload} />}
      {!data && loading && <Loading />}
      {data && data.items.length === 0 && <Empty title="No runs match">Start a run from a workflow page.</Empty>}
      {data && data.items.length > 0 && (
        <div className="card table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th>Run</th>
                <th>Workflow</th>
                <th>Status</th>
                <th>Mode</th>
                <th>Trigger</th>
                <th>LLM calls</th>
                <th>Started</th>
              </tr>
            </thead>
            <tbody>
              {data.items.map((r) => (
                <tr key={r.id}>
                  <td>
                    <Link to={`/runs/${r.id}`}>#{r.id}</Link>
                    {r.replay_of_run_id && <div className="small muted">replay of #{r.replay_of_run_id}</div>}
                  </td>
                  <td>
                    {r.workflow_name} <span className="muted small">v{r.version_no}</span>
                  </td>
                  <td>
                    <StatusBadge status={r.status} />
                  </td>
                  <td>
                    <ModeBadge mode={r.mode} />
                  </td>
                  <td>{r.trigger_type}</td>
                  <td>{r.llm_calls}</td>
                  <td>{when(r.created_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <nav className="pager" aria-label="Pagination">
            <button type="button" className="btn" disabled={page <= 1} onClick={() => set("page", String(page - 1))}>
              Previous
            </button>
            <span>
              Page {page} of {pages} · {data.total} runs
            </span>
            <button type="button" className="btn" disabled={page >= pages} onClick={() => set("page", String(page + 1))}>
              Next
            </button>
          </nav>
        </div>
      )}
    </section>
  );
}
