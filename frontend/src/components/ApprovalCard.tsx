import { useState } from "react";
import { Link } from "react-router-dom";
import { post } from "../api/client";
import type { Approval } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { Json, StatusBadge } from "./States";
import { when } from "../format";

/**
 * One approval: the exact payload the tool will receive (hash-pinned), the evidence behind it,
 * and approve / reject controls for approvers. A rejection needs a reason.
 */
export function ApprovalCard({ approval, onDecided }: { approval: Approval; onDecided: () => void }) {
  const { can } = useAuth();
  const [reason, setReason] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const pending = approval.status === "pending";
  const titleId = `approval-${approval.id}`;

  async function decide(approve: boolean) {
    if (!approve && reason.trim().length < 3) {
      setError("Give a reason (at least 3 characters) to reject.");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await post(`/api/v1/approvals/${approval.id}/${approve ? "approve" : "reject"}`, {
        reason: reason.trim() || null,
      });
      onDecided();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <article className="card approval" aria-labelledby={titleId}>
      <div className="row-between">
        <h3 id={titleId}>
          <code>{approval.tool_name}</code> → {approval.target}
        </h3>
        <StatusBadge status={approval.status} />
      </div>
      <p className="small muted">
        <Link to={`/runs/${approval.run_id}`}>Run #{approval.run_id}</Link> · {approval.workflow_name} · step{" "}
        <code>{approval.step_id}</code> · requested {when(approval.requested_at)}
      </p>
      <div className="grid-2">
        <div>
          <h4>Exact payload</h4>
          <Json value={approval.payload} label={`Payload for approval ${approval.id}`} />
          <p className="small muted">
            SHA-256 <code className="hash">{approval.payload_sha256}</code>
            <br />
            The tool runs with exactly this payload, or not at all.
          </p>
        </div>
        <div>
          <h4>Evidence</h4>
          <Json value={approval.evidence} label={`Evidence for approval ${approval.id}`} />
        </div>
      </div>
      {!pending && (
        <p className="small">
          Decided {when(approval.decided_at)}
          {approval.reason && <> · “{approval.reason}”</>}
        </p>
      )}
      {pending && can("admin", "approver") && (
        <div className="review-actions">
          <label htmlFor={`reason-${approval.id}`}>Reason (required to reject)</label>
          <input id={`reason-${approval.id}`} value={reason} onChange={(e) => setReason(e.target.value)} maxLength={1000} />
          {error && (
            <p className="field-error" role="alert">
              {error}
            </p>
          )}
          <div className="actions">
            <button type="button" className="btn btn-primary" disabled={busy} onClick={() => void decide(true)}>
              Approve
            </button>
            <button type="button" className="btn" disabled={busy} onClick={() => void decide(false)}>
              Reject
            </button>
          </div>
        </div>
      )}
    </article>
  );
}
