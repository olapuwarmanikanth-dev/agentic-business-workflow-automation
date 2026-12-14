import { useState } from "react";
import { request } from "../api/client";
import type { Approval } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { ApprovalCard } from "../components/ApprovalCard";
import { Empty, ErrorState, Loading, Notice } from "../components/States";
import { useAsync } from "../hooks/useAsync";

const TABS = ["pending", "approved", "rejected", "cancelled"] as const;

export function ApprovalsPage() {
  const { can } = useAuth();
  const [tab, setTab] = useState<(typeof TABS)[number]>("pending");
  const { data, error, loading, reload } = useAsync(
    () => request<Approval[]>(`/api/v1/approvals?status=${tab}`),
    [tab],
  );

  return (
    <section className="page">
      <h1>Approvals</h1>
      <p className="muted">
        Every side effect (email, ticket, CRM update, refund, file) waits here until a person approves the exact
        payload.
      </p>
      {!can("admin", "approver") && <Notice>You can see approvals, but only approvers and admins can decide.</Notice>}
      <div className="tabs" role="tablist" aria-label="Approval status">
        {TABS.map((t) => (
          <button
            key={t}
            type="button"
            role="tab"
            aria-selected={tab === t}
            className={`btn ${tab === t ? "btn-primary" : ""}`}
            onClick={() => setTab(t)}
          >
            {t}
          </button>
        ))}
      </div>
      {error && <ErrorState message={error} onRetry={reload} />}
      {!data && loading && <Loading />}
      {data && data.length === 0 && <Empty title={`No ${tab} approvals`} />}
      {data?.map((a) => (
        <ApprovalCard key={a.id} approval={a} onDecided={reload} />
      ))}
    </section>
  );
}
