import { useEffect, useState, type FormEvent } from "react";
import { request } from "../api/client";
import { useAuth } from "../auth/AuthContext";

const DEMO_USERS = [
  ["admin@demo.local", "admin"],
  ["editor@demo.local", "builds and runs workflows"],
  ["approver@demo.local", "approves side effects"],
  ["viewer@demo.local", "read only"],
];

export function LoginPage() {
  const { login, guestLogin } = useAuth();
  const [guestEnabled, setGuestEnabled] = useState(false);

  useEffect(() => {
    request<{ enabled: boolean }>("/api/v1/auth/guest").then(
      (r) => setGuestEnabled(r.enabled),
      () => setGuestEnabled(false),
    );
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
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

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

  return (
    <div className="login-wrap">
      <form className="card login-card" onSubmit={(e) => void submit(e)} aria-labelledby="login-title">
        <h1 id="login-title">Agentic Workflow Automation</h1>
        <p className="muted small">
          Governed AI workflows: typed steps, permission-checked tools, human approval before any side
          effect, full audit trail. Demo data and connectors are synthetic.
        </p>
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
        {guestEnabled && (
          <div className="guest-entry">
            <button type="button" className="btn" disabled={busy} onClick={() => void guest()}>
              Explore as a guest (read-only)
            </button>
            <p className="muted small">No account needed. Browse templates, workflows, runs and the audit trail on synthetic data. Nothing can be changed or run.</p>
          </div>
        )}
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
