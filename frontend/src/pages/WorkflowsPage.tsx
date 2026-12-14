import { useState } from "react";
import { Link } from "react-router-dom";
import { post, qs, request } from "../api/client";
import type { Workflow } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { Empty, ErrorState, Loading, Notice, StatusBadge } from "../components/States";
import { when } from "../format";
import { useAsync } from "../hooks/useAsync";

export function WorkflowsPage() {
  const { can } = useAuth();
  const [archived, setArchived] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const { data, error, loading, reload } = useAsync(
    () => request<Workflow[]>(`/api/v1/workflows${qs({ include_archived: archived ? "true" : null })}`),
    [archived],
  );

  async function act(wf: Workflow, action: "pause" | "resume") {
    setActionError(null);
    try {
      await post(`/api/v1/workflows/${wf.id}/${action}`);
      reload();
    } catch (e) {
      setActionError(e instanceof Error ? e.message : String(e));
    }
  }

  return (
    <section className="page">
      <div className="row-between">
        <h1>Workflows</h1>
        <div className="actions">
          <label className="inline">
            <input type="checkbox" checked={archived} onChange={(e) => setArchived(e.target.checked)} />
            Show archived
          </label>
          {can("admin", "editor") && (
            <Link className="btn btn-primary" to="/templates">
              New from template
            </Link>
          )}
        </div>
      </div>
      {actionError && <Notice kind="warn">{actionError}</Notice>}
      {error && <ErrorState message={error} onRetry={reload} />}
      {!data && loading && <Loading />}
      {data && data.length === 0 && (
        <Empty title="No workflows yet">Create one from a template to get started.</Empty>
      )}
      {data && data.length > 0 && (
        <div className="card table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th>Name</th>
                <th>Key</th>
                <th>Status</th>
                <th>Published</th>
                <th>Updated</th>
                {can("admin", "editor") && <th>Actions</th>}
              </tr>
            </thead>
            <tbody>
              {data.map((wf) => (
                <tr key={wf.id}>
                  <td>
                    <Link to={`/workflows/${wf.id}`}>{wf.name}</Link>
                    {wf.template && <div className="small muted">from template {wf.template}</div>}
                  </td>
                  <td>
                    <code>{wf.key}</code>
                  </td>
                  <td>
                    <StatusBadge status={wf.status} />
                  </td>
                  <td>{wf.published_version_no ? `v${wf.published_version_no}` : <span className="muted">draft only</span>}</td>
                  <td>{when(wf.updated_at)}</td>
                  {can("admin", "editor") && (
                    <td>
                      {wf.status === "active" && (
                        <button type="button" className="btn" onClick={() => void act(wf, "pause")}>
                          Pause
                        </button>
                      )}
                      {wf.status === "paused" && (
                        <button type="button" className="btn" onClick={() => void act(wf, "resume")}>
                          Resume
                        </button>
                      )}
                    </td>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
