import { useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { download, post, request } from "../api/client";
import type { RunDetail, StepRun } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { ApprovalCard } from "../components/ApprovalCard";
import { ErrorState, Json, Loading, ModeBadge, Notice, StatusBadge } from "../components/States";
import { ms, when } from "../format";
import { useAsync } from "../hooks/useAsync";

const TERMINAL = new Set(["succeeded", "failed", "dead_letter", "cancelled", "rejected"]);
const POLL_MS = 2000;

function Attempt({ step }: { step: StepRun }) {
  return (
    <li className={`timeline-item st-border-${step.status}`}>
      <div className="row-between">
        <span>
          <strong>{step.step_id}</strong>
          {step.attempt > 1 && <span className="muted small"> · attempt {step.attempt}</span>}
          {step.used_fallback && (
            <span className="badge st-retry_scheduled" title="The provider failed; a deterministic fallback produced this output">
              fallback
            </span>
          )}
        </span>
        <span>
          <StatusBadge status={step.status} /> <span className="small muted">{ms(step.duration_ms)}</span>
        </span>
      </div>
      {step.error && (
        <p className="field-error small">
          {step.error_kind && <code>{step.error_kind}</code>} {step.error}
        </p>
      )}
      {(step.inputs || step.output) && (
        <details>
          <summary className="small">Inputs and output</summary>
          <div className="grid-2">
            <div>
              <h4>Inputs</h4>
              <Json value={step.inputs} />
            </div>
            <div>
              <h4>Output</h4>
              <Json value={step.output} />
            </div>
          </div>
        </details>
      )}
    </li>
  );
}

export function RunDetailPage() {
  const { id = "" } = useParams();
  const navigate = useNavigate();
  const { can } = useAuth();
  const [actionError, setActionError] = useState<string | null>(null);
  const { data: run, error, loading, reload } = useAsync(() => request<RunDetail>(`/api/v1/runs/${id}`), [id]);

  // The worker runs in the background: poll until the run reaches a final state.
  const live = run !== null && !TERMINAL.has(run.status);
  useEffect(() => {
    if (!live) return;
    const t = window.setInterval(reload, POLL_MS);
    return () => window.clearInterval(t);
  }, [live, reload]);

  async function act(action: "cancel" | "replay") {
    setActionError(null);
    try {
      const out = await post<RunDetail>(`/api/v1/runs/${id}/${action}`, action === "replay" ? {} : undefined);
      if (action === "replay") navigate(`/runs/${out.id}`);
      else reload();
    } catch (e) {
      setActionError(e instanceof Error ? e.message : String(e));
    }
  }

  if (error && !run) return <ErrorState message={error} onRetry={reload} />;
  if (!run) return <Loading />;
  const pending = run.approvals.filter((a) => a.status === "pending");
  return (
    <section className="page">
      <p>
        <Link to="/runs">← Runs</Link>
      </p>
      <div className="row-between">
        <h1>
          Run #{run.id} <StatusBadge status={run.status} /> <ModeBadge mode={run.mode} />
        </h1>
        <div className="actions">
          <button
            type="button"
            className="btn"
            onClick={() =>
              void download(`/api/v1/runs/${run.id}/report`, `run-${run.id}-report.json`).catch((e: unknown) =>
                setActionError(e instanceof Error ? e.message : String(e)),
              )
            }
          >
            Download report
          </button>
          {can("admin", "editor") && (
            <>
            {!TERMINAL.has(run.status) && (
              <button type="button" className="btn" onClick={() => void act("cancel")}>
                Cancel run
              </button>
            )}
              {TERMINAL.has(run.status) && (
                <button type="button" className="btn" onClick={() => void act("replay")}>
                  Replay
                </button>
              )}
            </>
          )}
        </div>
      </div>
      {live && (
        <p className="small muted" role="status">
          {loading ? "Refreshing…" : "Live: refreshing every 2 s while the run is in progress."}
        </p>
      )}
      {actionError && <Notice kind="warn">{actionError}</Notice>}
      {run.mode === "dry_run" && (
        <Notice>Dry run: side effects were recorded in the ledger but nothing was sent to a connector.</Notice>
      )}
      {run.error && (
        <Notice kind="warn">
          Stopped at <code>{run.error_step_id}</code>: {run.error}
        </Notice>
      )}
      <dl className="kv card">
        <dt>Workflow</dt>
        <dd>
          <Link to={`/workflows/${run.workflow_id}`}>{run.workflow_name}</Link> v{run.version_no}
        </dd>
        <dt>Trigger</dt>
        <dd>{run.trigger_type}</dd>
        <dt>Created</dt>
        <dd>{when(run.created_at)}</dd>
        <dt>Finished</dt>
        <dd>{when(run.finished_at)}</dd>
        <dt>LLM usage</dt>
        <dd>
          {run.llm_calls} calls · {run.tokens_used} tokens · ${run.cost_usd.toFixed(4)}
        </dd>
        {run.replay_of_run_id && (
          <>
            <dt>Replay of</dt>
            <dd>
              <Link to={`/runs/${run.replay_of_run_id}`}>#{run.replay_of_run_id}</Link>
              {run.replay_from_step && <> from step {run.replay_from_step}</>}
            </dd>
          </>
        )}
      </dl>
      {pending.length > 0 && (
        <>
          <h2>Waiting for approval</h2>
          {pending.map((a) => (
            <ApprovalCard key={a.id} approval={a} onDecided={reload} />
          ))}
        </>
      )}
      <div className="split">
        <div className="card">
          <h2>Timeline</h2>
          {run.steps.length === 0 ? (
            <p className="muted">No step has started yet. Is the worker running?</p>
          ) : (
            <ol className="timeline">
              {run.steps.map((s) => (
                <Attempt key={s.id} step={s} />
              ))}
            </ol>
          )}
        </div>
        <div className="card">
          <h2>Input</h2>
          <Json value={run.input} label="Run input" />
          {run.approvals.length > pending.length && (
            <>
              <h2>Decided approvals</h2>
              <ul>
                {run.approvals
                  .filter((a) => a.status !== "pending")
                  .map((a) => (
                    <li key={a.id}>
                      <code>{a.tool_name}</code> <StatusBadge status={a.status} />
                      {a.reason && <span className="small muted"> “{a.reason}”</span>}
                    </li>
                  ))}
              </ul>
            </>
          )}
        </div>
      </div>
    </section>
  );
}
