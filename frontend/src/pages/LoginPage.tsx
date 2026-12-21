import { useEffect, useState, type FormEvent } from "react";
import { ApiError, request } from "../api/client";
import { useAuth } from "../auth/AuthContext";
import { shouldRetry, wantsPassword } from "../auth/demoAccess";
import { DemoPicker, WakingUp } from "../components/DemoPicker";

const DEMO_USERS = [
  ["admin@demo.local", "admin"],
  ["editor@demo.local", "builds and runs workflows"],
  ["approver@demo.local", "approves side effects"],
  ["viewer@demo.local", "read only"],
];

const OPTIONS = [
  { id: "guest", title: "Guest (read-only)", what: "Browse templates, workflows, runs, approvals and the audit trail on synthetic data. Nothing can be changed or run." },
  { id: "editor", title: "Editor", what: "Builds and runs workflows." },
  { id: "approver", title: "Approver", what: "Approves side effects before they happen." },
  { id: "admin", title: "Admin", what: "Manages members, connectors and settings." },
];

type Mode = "checking" | "guest" | "password";

export function LoginPage() {
  const { login, guestLogin } = useAuth();
  const [mode, setMode] = useState<Mode>(wantsPassword() ? "password" : "checking");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (wantsPassword()) return;
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const check = (attempt: number) => {
      request<{ enabled: boolean }>("/api/v1/auth/guest").then(
        (r) => !cancelled && setMode(r.enabled ? "guest" : "password"),
        (err: unknown) => {
          if (cancelled) return;
          // A sleeping free-plan server answers 502/503 or not at all for up to a minute.
          if (shouldRetry(err instanceof ApiError ? err.status : 0, attempt)) timer = setTimeout(() => check(attempt + 1), 4000);
          else setMode("password");
        },
      );
    };
    check(1);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, []);

  async function guest() {
    setBusy(true);
    setError(null);
    try {
      await guestLogin();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await login(email, password);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  const intro = (
    <>
      <h1 id="login-title">Agentic Workflow Automation</h1>
      <p className="muted small">
        Governed AI workflows: typed steps, permission-checked tools, human approval before any side
        effect, full audit trail. Demo data and connectors are synthetic.
      </p>
    </>
  );

  if (mode === "checking")
    return (
      <div className="login-wrap">
        <div className="card login-card" aria-labelledby="login-title">
          {intro}
          <WakingUp />
        </div>
      </div>
    );

  if (mode === "guest")
    return (
      <div className="login-wrap">
        <div className="card login-card" aria-labelledby="login-title">
          {intro}
          <DemoPicker options={OPTIONS} busy={busy} error={error} onEnter={() => void guest()} />
        </div>
      </div>
    );

  return (
    <div className="login-wrap">
      <form className="card login-card" onSubmit={(e) => void submit(e)} aria-labelledby="login-title">
        {intro}
        <label htmlFor="email">Email</label>
        <input id="email" type="email" autoComplete="username" value={email} onChange={(e) => setEmail(e.target.value)} required />
        <label htmlFor="password">Password</label>
        <input
          id="password"
          type="password"
          autoComplete="current-password"
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          required
        />
        {error && (
          <p className="field-error" role="alert">
            {error}
          </p>
        )}
        <button type="submit" className="btn btn-primary" disabled={busy}>
          {busy ? "Signing in…" : "Sign in"}
        </button>
        <details className="small">
          <summary>Demo accounts</summary>
          <ul>
            {DEMO_USERS.map(([mail, what]) => (
              <li key={mail}>
                <code>{mail}</code> — {what}
              </li>
            ))}
          </ul>
          <p className="muted">The password is the DEMO_PASSWORD the server was seeded with.</p>
        </details>
      </form>
    </div>
  );
}
