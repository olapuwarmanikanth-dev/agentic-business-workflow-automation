import { useState } from "react";

export type DemoOption = { id: string; title: string; what: string };

export function WakingUp() {
  return (
    <p className="muted small" role="status">
      Waking up the demo server… The free plan sleeps when idle, so the first visit can take up to a minute.
    </p>
  );
}

/**
 * The live demo's sign-in: pick how to explore. Only the read-only guest is open to the public;
 * the other roles are listed so visitors see what exists, and need their own copy of the project.
 */
export function DemoPicker({ options, busy, error, onEnter }: { options: DemoOption[]; busy: boolean; error: string | null; onEnter: () => void }) {
  const [choice, setChoice] = useState(options[0].id);
  return (
    <div className="demo-picker">
      <fieldset>
        <legend>Choose how to explore</legend>
        {options.map((o, i) => {
          const open = i === 0;
          return (
            <label key={o.id} className={`demo-option${open ? "" : " locked"}`}>
              <input type="radio" name="demo-role" value={o.id} checked={choice === o.id} disabled={!open} onChange={() => setChoice(o.id)} />
              <span>
                <b>{o.title}</b>
                {!open && <span className="demo-tag">run your own copy</span>}
                <br />
                <span className="muted small">{o.what}</span>
              </span>
            </label>
          );
        })}
      </fieldset>
      {error && (
        <p className="field-error" role="alert">
          {error}
        </p>
      )}
      <button type="button" className="btn btn-primary" disabled={busy} onClick={onEnter}>
        {busy ? "Opening the demo…" : "Enter the demo"}
      </button>
      <p className="muted small">
        No account or password needed. Full-access roles are for your own copy: see “Run it” in the project README.
      </p>
    </div>
  );
}
