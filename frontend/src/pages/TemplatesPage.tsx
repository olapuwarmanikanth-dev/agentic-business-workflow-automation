import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { post, request } from "../api/client";
import type { Template, Workflow } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { ErrorState, Loading, Notice } from "../components/States";
import { useAsync } from "../hooks/useAsync";

function stepLabel(step: Record<string, unknown>): string {
  if (step.kind === "agent") return `AI: ${String(step.task)}`;
  return String(step.tool);
}

export function TemplatesPage() {
  const { can } = useAuth();
  const navigate = useNavigate();
  const [busy, setBusy] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const { data, error, loading, reload } = useAsync(() => request<Template[]>("/api/v1/templates"), []);

  async function use(t: Template) {
    setBusy(t.key);
    setActionError(null);
    try {
      const wf = await post<Workflow>(`/api/v1/templates/${t.key}/instantiate`, {});
      navigate(`/workflows/${wf.id}`);
    } catch (e) {
      setActionError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(null);
    }
  }

  return (
    <section className="page">
      <h1>Templates</h1>
      <p className="muted">
        Six reviewed workflows. Using one creates and publishes a copy in your organization, which you can then run.
      </p>
      {actionError && <Notice kind="warn">{actionError}</Notice>}
      {error && <ErrorState message={error} onRetry={reload} />}
      {!data && loading && <Loading />}
      <div className="grid-2">
        {data?.map((t) => (
          <article key={t.key} className="card" aria-labelledby={`tpl-${t.key}`}>
            <h2 id={`tpl-${t.key}`}>{t.name}</h2>
            <p>{t.description}</p>
            <p className="small muted">
              Trigger: <strong>{t.trigger.type}</strong> · input: <code>{t.input_schema}</code>
            </p>
            <ol className="pipeline" aria-label="Steps">
              {t.steps.map((s) => (
                <li key={String(s.id)} className={`pipe-step pipe-${String(s.kind)}`}>
                  <span className="pipe-id">{String(s.id)}</span>
                  <span className="small muted">{stepLabel(s)}</span>
                </li>
              ))}
            </ol>
            {can("admin", "editor") && (
              <button type="button" className="btn btn-primary" disabled={busy !== null} onClick={() => void use(t)}>
                {busy === t.key ? "Creating…" : "Use template"}
              </button>
            )}
          </article>
        ))}
      </div>
    </section>
  );
}
