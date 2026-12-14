import { useState } from "react";
import { qs, request } from "../api/client";
import type { AuditEvent, Page } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { Empty, ErrorState, Loading, Notice } from "../components/States";
import { when } from "../format";
import { useAsync } from "../hooks/useAsync";

const PAGE_SIZE = 50;
const ACTIONS = ["", "workflow.", "run.", "approval.", "action.", "email.", "org.", "integration.", "auth."];

export function AuditPage() {
  const { can } = useAuth();
  const [action, setAction] = useState("");
  const [page, setPage] = useState(1);
  const { data, error, loading, reload } = useAsync(
    () => request<Page<AuditEvent>>(`/api/v1/audit${qs({ action, page, page_size: PAGE_SIZE })}`),
    [action, page],
  );
  if (!can("admin")) return <Notice kind="warn">The audit log is visible to admins only.</Notice>;
  const pages = data ? Math.max(1, Math.ceil(data.total / PAGE_SIZE)) : 1;

  return (
    <section className="page">
      <h1>Audit log</h1>
      <p className="muted">Append-only. Secrets and personal data in details are redacted before they are stored.</p>
      <div className="filters">
        <label>
          Action
          <select
            value={action}
            onChange={(e) => {
              setAction(e.target.value);
              setPage(1);
            }}
          >
            {ACTIONS.map((a) => (
              <option key={a} value={a}>
                {a ? `${a}*` : "All"}
              </option>
            ))}
          </select>
        </label>
      </div>
      {error && <ErrorState message={error} onRetry={reload} />}
      {!data && loading && <Loading />}
      {data && data.items.length === 0 && <Empty title="No events" />}
      {data && data.items.length > 0 && (
        <div className="card table-wrap">
          <table className="table compact">
            <thead>
              <tr>
                <th>When</th>
                <th>Actor</th>
                <th>Action</th>
                <th>Entity</th>
                <th>Details</th>
              </tr>
            </thead>
            <tbody>
              {data.items.map((e) => (
                <tr key={e.id}>
                  <td>{when(e.created_at)}</td>
                  <td>{e.actor_email ?? <span className="muted">system</span>}</td>
                  <td>
                    <code>{e.action}</code>
                  </td>
                  <td>
                    {e.entity_type} #{e.entity_id}
                  </td>
                  <td className="clip mono small">{JSON.stringify(e.details)}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <nav className="pager" aria-label="Pagination">
            <button type="button" className="btn" disabled={page <= 1} onClick={() => setPage(page - 1)}>
              Previous
            </button>
            <span>
              Page {page} of {pages} · {data.total} events
            </span>
            <button type="button" className="btn" disabled={page >= pages} onClick={() => setPage(page + 1)}>
              Next
            </button>
          </nav>
        </div>
      )}
    </section>
  );
}
