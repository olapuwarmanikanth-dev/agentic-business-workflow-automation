import { useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { patch, post, request } from "../api/client";
import type { Integration, SandboxKind, SandboxRow } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { Empty, ErrorState, Loading, ModeBadge, Notice } from "../components/States";
import { useAsync } from "../hooks/useAsync";

const KINDS: { kind: SandboxKind; label: string }[] = [
  { kind: "tickets", label: "Tickets" },
  { kind: "files", label: "Files" },
  { kind: "outbox", label: "Sent email" },
  { kind: "inbox", label: "Inbox" },
  { kind: "crm", label: "CRM contacts" },
  { kind: "refunds", label: "Refunds" },
];

function Integrations() {
  const { can } = useAuth();
  const [actionError, setActionError] = useState<string | null>(null);
  const { data, error, loading, reload } = useAsync(() => request<Integration[]>("/api/v1/integrations"), []);

  async function setMode(i: Integration, mode: Integration["mode"]) {
    setActionError(null);
    try {
      await patch(`/api/v1/integrations/${i.id}`, { mode });
      reload();
    } catch (e) {
      setActionError(e instanceof Error ? e.message : String(e));
    }
  }

  if (error) return <ErrorState message={error} onRetry={reload} />;
  if (!data && loading) return <Loading />;
  return (
    <div className="card table-wrap">
      <h2>Integrations</h2>
      <p className="small muted">
        All connectors are mocks backed by sandbox tables. A run only writes to the sandbox when both the run and the
        integration are in sandbox mode; otherwise the action is recorded as a dry run.
      </p>
      {actionError && <Notice kind="warn">{actionError}</Notice>}
      <table className="table compact">
        <thead>
          <tr>
            <th>Connector</th>
            <th>Name</th>
            <th>Mode</th>
            <th>Credentials</th>
          </tr>
        </thead>
        <tbody>
          {data?.map((i) => (
            <tr key={i.id}>
              <td>
                <code>{i.connector}</code>
              </td>
              <td>{i.name}</td>
              <td>
                {can("admin") ? (
                  <select
                    aria-label={`Mode for ${i.connector}`}
                    value={i.mode}
                    onChange={(e) => void setMode(i, e.target.value as Integration["mode"])}
                  >
                    <option value="dry_run">dry run</option>
                    <option value="sandbox">sandbox</option>
                  </select>
                ) : (
                  <ModeBadge mode={i.mode} />
                )}
              </td>
              <td className="small muted">{i.credentials.length ? `${i.credentials.length} (metadata only)` : "none"}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function InboxForm({ onSent }: { onSent: () => void }) {
  const [from, setFrom] = useState("customer@example.com");
  const [subject, setSubject] = useState("Invoice INV-1001 charged twice");
  const [body, setBody] = useState("Hello, I was billed twice for invoice INV-1001. Please refund the duplicate charge.");
  const [result, setResult] = useState<number[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    try {
      const out = await post<{ message_id: number; run_ids: number[] }>("/api/v1/sandbox/inbox", { from, subject, body });
      setResult(out.run_ids);
      onSent();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }

  return (
    <form className="card form-grid" onSubmit={(e) => void submit(e)}>
      <h2>Simulate an inbound email</h2>
      <p className="small muted">Starts every active workflow with an email trigger.</p>
      <label htmlFor="mail-from">From</label>
      <input id="mail-from" type="email" value={from} onChange={(e) => setFrom(e.target.value)} required />
      <label htmlFor="mail-subject">Subject</label>
      <input id="mail-subject" value={subject} onChange={(e) => setSubject(e.target.value)} required maxLength={255} />
      <label htmlFor="mail-body">Body</label>
      <textarea id="mail-body" rows={4} value={body} onChange={(e) => setBody(e.target.value)} required />
      {error && (
        <p className="field-error" role="alert">
          {error}
        </p>
      )}
      {result && (
        <Notice kind="success">
          Delivered.{" "}
          {result.length === 0
            ? "No active workflow listens for email."
            : result.map((id) => (
                <Link key={id} to={`/runs/${id}`}>
                  Run #{id}{" "}
                </Link>
              ))}
        </Notice>
      )}
      <button type="submit" className="btn btn-primary">
        Deliver email
      </button>
    </form>
  );
}

function SandboxTable({ kind, tick }: { kind: SandboxKind; tick: number }) {
  const { data, error, loading, reload } = useAsync(() => request<SandboxRow[]>(`/api/v1/sandbox/${kind}`), [kind, tick]);
  if (error) return <ErrorState message={error} onRetry={reload} />;
  if (!data && loading) return <Loading />;
  if (!data || data.length === 0) return <Empty title="Nothing here yet" />;
  const cols = Object.keys(data[0]);
  return (
    <div className="table-wrap">
      <table className="table compact" aria-label={`Sandbox ${kind}`}>
        <thead>
          <tr>
            {cols.map((c) => (
              <th key={c}>{c.replaceAll("_", " ")}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {data.map((row) => (
            <tr key={String(row.id)}>
              {cols.map((c) => (
                <td key={c} className={c === "body" || c === "content" || c === "notes" ? "clip" : undefined}>
                  {row[c] === null ? <span className="muted">—</span> : String(row[c])}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function ConnectorsPage() {
  const { can } = useAuth();
  const [kind, setKind] = useState<SandboxKind>("tickets");
  const [tick, setTick] = useState(0);
  return (
    <section className="page">
      <h1>Connectors &amp; sandbox</h1>
      <div className="grid-2">
        <Integrations />
        {can("admin", "editor") && <InboxForm onSent={() => setTick((t) => t + 1)} />}
      </div>
      <div className="card">
        <div className="row-between">
          <h2>Sandbox data</h2>
          <button type="button" className="btn" onClick={() => setTick((t) => t + 1)}>
            Refresh
          </button>
        </div>
        <div className="tabs" role="tablist" aria-label="Sandbox table">
          {KINDS.map((k) => (
            <button
              key={k.kind}
              type="button"
              role="tab"
              aria-selected={kind === k.kind}
              className={`btn ${kind === k.kind ? "btn-primary" : ""}`}
              onClick={() => setKind(k.kind)}
            >
              {k.label}
            </button>
          ))}
        </div>
        <SandboxTable kind={kind} tick={tick} />
      </div>
    </section>
  );
}
