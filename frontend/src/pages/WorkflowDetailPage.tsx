import { useState, type FormEvent } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { ApiError, post, request } from "../api/client";
import type { Run, Template, Version, WorkflowDetail } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { ErrorState, Json, Loading, StatusBadge } from "../components/States";
import { when } from "../format";
import { useAsync } from "../hooks/useAsync";

interface Loaded {
  wf: WorkflowDetail;
  version: Version;
  sample: Record<string, unknown>;
}

async function load(id: string): Promise<Loaded> {
  const wf = await request<WorkflowDetail>(`/api/v1/workflows/${id}`);
  const no = wf.published_version_no ?? wf.latest_version_no;
  const [version, sample] = await Promise.all([
    request<Version>(`/api/v1/workflows/${id}/versions/${no}`),
    wf.template
      ? request<Template>(`/api/v1/templates/${wf.template}`).then((t) => t.sample_input)
      : Promise.resolve({}),
  ]);
  return { wf, version, sample };
}

function StepList({ version }: { version: Version }) {
  const defs = (version.definition.steps as Record<string, unknown>[] | undefined) ?? [];
  return (
    <ol className="pipeline vertical" aria-label="Workflow steps">
      {version.steps.map((s) => {
        const def = defs.find((d) => d.id === s.step_id) ?? {};
        return (
          <li key={s.step_id} className={`pipe-step pipe-${s.kind}`}>
            <div className="row-between">
              <span>
                <span className="pipe-id">{s.step_id}</span>{" "}
                <span className="muted small">{s.kind === "agent" ? `AI task: ${s.task}` : `tool: ${s.tool_name}`}</span>
              </span>
              {s.requires_approval && <span className="badge st-waiting_approval">needs approval</span>}
            </div>
            {"when" in def && (
              <div className="small muted">
                runs when <code>{JSON.stringify(def.when)}</code>
              </div>
            )}
            {"fallback" in def && <div className="small muted">fallback: {String(def.fallback)}</div>}
          </li>
        );
      })}
    </ol>
  );
}

function RunForm({ wf, sample }: { wf: WorkflowDetail; sample: Record<string, unknown> }) {
  const navigate = useNavigate();
  const [text, setText] = useState(() => JSON.stringify(sample, null, 2));
  const [dryRun, setDryRun] = useState(false);
  const [errors, setErrors] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    let input: unknown;
    try {
      input = JSON.parse(text);
    } catch {
      setErrors(["Input is not valid JSON."]);
      return;
    }
    setBusy(true);
    setErrors([]);
    try {
      // One key per click: a double submit or a retried request never starts two runs.
      const run = await post<Run>(`/api/v1/workflows/${wf.id}/runs`, { input, dry_run: dryRun }, {
        "Idempotency-Key": crypto.randomUUID(),
      });
      navigate(`/runs/${run.id}`);
    } catch (err) {
      setErrors(err instanceof ApiError && err.errors.length ? err.errors : [err instanceof Error ? err.message : String(err)]);
    } finally {
      setBusy(false);
    }
  }

  if (!wf.published_version_no) return <p className="muted">Publish a version before running this workflow.</p>;
  if (wf.status !== "active") return <p className="muted">This workflow is {wf.status}; resume it to start runs.</p>;
  return (
    <form className="form-grid" onSubmit={(e) => void submit(e)}>
      <label htmlFor="run-input">Input (JSON)</label>
      <textarea id="run-input" rows={12} className="mono" value={text} onChange={(e) => setText(e.target.value)} spellCheck={false} />
      <label className="inline">
        <input type="checkbox" checked={dryRun} onChange={(e) => setDryRun(e.target.checked)} />
        Dry run (record side effects, send nothing)
      </label>
      {errors.length > 0 && (
        <ul className="field-error" role="alert">
          {errors.map((m) => (
            <li key={m}>{m}</li>
          ))}
        </ul>
      )}
      <button type="submit" className="btn btn-primary" disabled={busy}>
        {busy ? "Starting…" : "Start run"}
      </button>
    </form>
  );
}

export function WorkflowDetailPage() {
  const { id = "" } = useParams();
  const { can } = useAuth();
  const { data, error, loading, reload } = useAsync(() => load(id), [id]);

  if (error) return <ErrorState message={error} onRetry={reload} />;
  if (!data || loading) return <Loading />;
  const { wf, version, sample } = data;
  return (
    <section className="page">
      <p>
        <Link to="/workflows">← Workflows</Link>
      </p>
      <div className="row-between">
        <h1>
          {wf.name} <StatusBadge status={wf.status} />
        </h1>
        <Link to={`/runs?workflow_id=${wf.id}`}>View runs</Link>
      </div>
      {wf.description && <p>{wf.description}</p>}
      <div className="split">
        <div>
          <div className="card">
            <h2>
              Steps <span className="muted small">v{version.version_no} · {version.state}</span>
            </h2>
            <StepList version={version} />
            <details>
              <summary>Definition JSON</summary>
              <Json value={version.definition} label="Workflow definition" />
            </details>
          </div>
          <div className="card table-wrap">
            <h2>Versions</h2>
            <table className="table compact">
              <thead>
                <tr>
                  <th>Version</th>
                  <th>State</th>
                  <th>SHA-256</th>
                  <th>Published</th>
                </tr>
              </thead>
              <tbody>
                {wf.versions.map((v) => (
                  <tr key={v.version_no}>
                    <td>v{v.version_no}</td>
                    <td>
                      <StatusBadge status={v.state} />
                    </td>
                    <td>
                      <code title={v.definition_sha256}>{v.definition_sha256.slice(0, 12)}…</code>
                    </td>
                    <td>{when(v.published_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
        <div className="card">
          <h2>Run now</h2>
          {can("admin", "editor") ? (
            <RunForm wf={wf} sample={sample} />
          ) : (
            <p className="muted">Only editors and admins can start runs.</p>
          )}
        </div>
      </div>
    </section>
  );
}
