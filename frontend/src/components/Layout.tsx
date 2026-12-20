import { useState } from "react";
import { NavLink, Outlet } from "react-router-dom";
import { useAuth } from "../auth/AuthContext";

const LINKS: { to: string; label: string; admin?: boolean }[] = [
  { to: "/", label: "Dashboard" },
  { to: "/workflows", label: "Workflows" },
  { to: "/templates", label: "Templates" },
  { to: "/runs", label: "Runs" },
  { to: "/approvals", label: "Approvals" },
  { to: "/connectors", label: "Connectors & sandbox" },
  { to: "/settings", label: "Organization" },
  { to: "/audit", label: "Audit log", admin: true },
];

export function Layout() {
  const { user, logout, can, switchOrg } = useAuth();
  const [open, setOpen] = useState(false);
  return (
    <div className="app">
      <a href="#main" className="skip-link">
        Skip to content
      </a>
      <header className="topbar">
        <button
          type="button"
          className="btn menu-btn"
          aria-expanded={open}
          aria-controls="sidenav"
          onClick={() => setOpen((o) => !o)}
        >
          Menu
        </button>
        <span className="brand">Workflow Automation</span>
        <span className="topbar-user">
          {user && user.memberships.length > 1 ? (
            <label className="inline">
              <span className="sr-only">Organization</span>
              <select
                value={user.organization_id}
                onChange={(e) => void switchOrg(Number(e.target.value))}
                aria-label="Organization"
              >
                {user.memberships.map((m) => (
                  <option key={m.organization_id} value={m.organization_id}>
                    {m.organization_name} ({m.role})
                  </option>
                ))}
              </select>
            </label>
          ) : (
            <span className="muted">{user?.organization_name}</span>
          )}
          <span className="muted">
            {user?.email} · <strong>{user?.role}</strong>
          </span>
          <button type="button" className="btn btn-ghost" onClick={logout}>
            Sign out
          </button>
        </span>
      </header>
      <nav id="sidenav" className={`sidenav ${open ? "open" : ""}`} aria-label="Main">
        {LINKS.filter((l) => !l.admin || can("admin")).map((l) => (
          <NavLink key={l.to} to={l.to} end={l.to === "/"} onClick={() => setOpen(false)}>
            {l.label}
          </NavLink>
        ))}
        <p className="nav-note">Portfolio demo · synthetic data · mock connectors only</p>
      </nav>
      <main id="main" className="content" tabIndex={-1}>
        {user?.is_guest && (
          <p className="guest-banner" role="note">
            Guest demo: read-only. You can look at every page; creating, running or approving is turned off. All data is synthetic and every connector is a mock.
          </p>
        )}
        <Outlet />
        <footer className="app-credit">
          Created and maintained by Manikanth Olapuwar ·{" "}
          <a href="https://github.com/olapuwarmanikanth-dev/agentic-business-workflow-automation">Source on GitHub</a> · MIT License
        </footer>
      </main>
    </div>
  );
}
