import type { ReactNode } from "react";

export function Loading({ label = "Loading…" }: { label?: string }) {
  return (
    <div className="state" role="status" aria-live="polite">
      <span className="spinner" aria-hidden="true" />
      {label}
    </div>
  );
}

export function Empty({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="state empty">
      <strong>{title}</strong>
      {children && <div className="muted">{children}</div>}
    </div>
  );
}

export function ErrorState({ message, onRetry }: { message: string; onRetry?: () => void }) {
  return (
    <div className="state error" role="alert">
      <strong>Something went wrong</strong>
      <div>{message}</div>
      {onRetry && (
        <button type="button" className="btn" onClick={onRetry}>
          Try again
        </button>
      )}
    </div>
  );
}

export function Notice({ kind = "info", children }: { kind?: "info" | "success" | "warn"; children: ReactNode }) {
  return (
    <div className={`notice notice-${kind}`} role={kind === "success" ? "status" : undefined}>
      {children}
    </div>
  );
}

/** Run, step, approval and workflow statuses share one colour scale. */
export function StatusBadge({ status }: { status: string }) {
  return <span className={`badge st-${status}`}>{status.replaceAll("_", " ")}</span>;
}

export function ModeBadge({ mode }: { mode: string }) {
  return (
    <span
      className={`badge mode-${mode}`}
      title={mode === "dry_run" ? "Side effects are recorded but not sent" : "Side effects go to the mock sandbox"}
    >
      {mode === "dry_run" ? "dry run" : "sandbox"}
    </span>
  );
}

export function Json({ value, label }: { value: unknown; label?: string }) {
  return (
    <pre className="json" aria-label={label} tabIndex={0}>
      {JSON.stringify(value, null, 2)}
    </pre>
  );
}
