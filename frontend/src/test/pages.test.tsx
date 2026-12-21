import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it } from "vitest";
import type { Approval, Me, Role } from "../api/types";
import App from "../App";
import { AuthProvider } from "../auth/AuthContext";
import { type Call, mockApi } from "./mockApi";

function me(role: Role, extra: Partial<Me> = {}): Me {
  return {
    id: 1,
    email: `${role}@demo.local`,
    full_name: role,
    organization_id: 1,
    organization_name: "Northwind",
    role,
    memberships: [{ organization_id: 1, organization_name: "Northwind", role }],
    ...extra,
  };
}

type RouteMap = Record<string, unknown>;

/** Sign in as `role` and render the app at `path`; `routes` maps "METHOD /path" to JSON bodies. */
function renderAt(path: string, role: Role | null, routes: RouteMap = {}, status: Record<string, number> = {}): Call[] {
  if (role) sessionStorage.setItem("wfauto.token", "t");
  const calls = mockApi((call) => {
    const key = `${call.method} ${call.url.split("?")[0]}`;
    if (key === "GET /api/v1/auth/me" && role) return { json: me(role) };
    if (key in routes) return { status: status[key] ?? 200, json: routes[key] };
    return undefined;
  });
  render(
    <MemoryRouter initialEntries={[path]}>
      <AuthProvider>
        <App />
      </AuthProvider>
    </MemoryRouter>,
  );
  return calls;
}

const approval: Approval = {
  id: 7,
  run_id: 3,
  workflow_id: 2,
  workflow_name: "Invoice extraction",
  step_id: "store_invoice",
  tool_name: "files.store_document",
  target: "files:invoices/INV-1001.json",
  payload: { name: "invoices/INV-1001.json", amount: 1250 },
  payload_sha256: "a".repeat(64),
  evidence: { vendor: "Acme Supplies" },
  status: "pending",
  requested_at: "2026-12-14T10:00:00Z",
  decided_by: null,
  decided_at: null,
  reason: null,
};

describe("login", () => {
  it("shows the server's error message", async () => {
    renderAt("/login", null, { "POST /api/v1/auth/login": { detail: "Invalid email or password" } }, {
      "POST /api/v1/auth/login": 401,
    });
    await userEvent.type(await screen.findByLabelText("Email"), "viewer@demo.local");
    await userEvent.type(screen.getByLabelText("Password"), "wrong");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Invalid email or password");
  });

  it("redirects to login without a session", async () => {
    renderAt("/runs", null);
    expect(await screen.findByLabelText("Email")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Agentic Workflow Automation" })).toBeInTheDocument();
  });
});

describe("dashboard", () => {
  it("renders metrics and says when no price is configured", async () => {
    renderAt("/", "viewer", {
      "GET /api/v1/dashboard": {
        days: 7,
        active_workflows: 2,
        paused_workflows: 1,
        runs_total: 4,
        runs_by_status: { succeeded: 3, dead_letter: 1 },
        success_rate: 0.75,
        failure_rate: 0.25,
        approvals_waiting: 1,
        avg_duration_seconds: 2.5,
        llm_calls: 5,
        tokens: 1200,
        cost_usd: null,
        fallback_rate: 0.2,
        provider: "mock",
      },
    });
    expect(await screen.findByText("75%")).toBeInTheDocument();
    expect(screen.getByText("2.5 s")).toBeInTheDocument();
    expect(screen.getByText("n/a")).toBeInTheDocument();
    expect(screen.getByText("dead letter")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Audit log" })).not.toBeInTheDocument();
  });
});

describe("approvals", () => {
  it("shows the exact payload and hash, and requires a reason to reject", async () => {
    const calls = renderAt("/approvals", "approver", {
      "GET /api/v1/approvals": [approval],
      "POST /api/v1/approvals/7/reject": { ...approval, status: "rejected" },
    });
    const card = await screen.findByRole("article");
    expect(within(card).getByLabelText("Payload for approval 7")).toHaveTextContent('"amount": 1250');
    expect(within(card).getByText("a".repeat(64))).toBeInTheDocument();

    await userEvent.click(within(card).getByRole("button", { name: "Reject" }));
    expect(within(card).getByRole("alert")).toHaveTextContent("Give a reason");
    expect(calls.some((c) => c.method === "POST")).toBe(false);

    await userEvent.type(within(card).getByLabelText(/Reason/), "wrong vendor");
    await userEvent.click(within(card).getByRole("button", { name: "Reject" }));
    await waitFor(() => expect(calls.some((c) => c.url.endsWith("/approvals/7/reject"))).toBe(true));
    expect(calls.find((c) => c.url.endsWith("/reject"))?.body).toEqual({ reason: "wrong vendor" });
  });

  it("hides decision controls from viewers", async () => {
    renderAt("/approvals", "viewer", { "GET /api/v1/approvals": [approval] });
    await screen.findByRole("article");
    expect(screen.queryByRole("button", { name: "Approve" })).not.toBeInTheDocument();
    expect(screen.getByText(/only approvers and admins can decide/)).toBeInTheDocument();
  });
});

describe("workflow run form", () => {
  const routes: RouteMap = {
    "GET /api/v1/workflows/2": {
      id: 2,
      key: "invoice-extraction",
      name: "Invoice extraction",
      description: "",
      template: "invoice-extraction",
      status: "active",
      published_version_no: 1,
      latest_version_no: 1,
      created_at: "2026-12-14T10:00:00Z",
      updated_at: "2026-12-14T10:00:00Z",
      versions: [
        { version_no: 1, state: "published", definition_sha256: "b".repeat(64), created_at: "2026-12-14T10:00:00Z", published_at: "2026-12-14T10:00:00Z" },
      ],
    },
    "GET /api/v1/workflows/2/versions/1": {
      workflow_id: 2,
      version_no: 1,
      state: "published",
      definition_sha256: "b".repeat(64),
      created_at: "2026-12-14T10:00:00Z",
      published_at: "2026-12-14T10:00:00Z",
      definition: { steps: [{ id: "extract", kind: "agent", fallback: "regex_invoice_extractor" }] },
      steps: [
        { position: 0, step_id: "extract", kind: "agent", tool_name: null, task: "extract", requires_approval: false },
        { position: 1, step_id: "store", kind: "tool", tool_name: "files.store_document", task: null, requires_approval: true },
      ],
    },
    "GET /api/v1/templates/invoice-extraction": { sample_input: { document_name: "inv.txt", content: "Total: 10" } },
    "POST /api/v1/workflows/2/runs": { detail: { message: "Input is invalid", errors: ["content: field required"] } },
  };

  it("prefills the sample input, sends an idempotency key and lists validation errors", async () => {
    const calls = renderAt("/workflows/2", "editor", routes, { "POST /api/v1/workflows/2/runs": 422 });
    const input = await screen.findByLabelText("Input (JSON)");
    expect((input as HTMLTextAreaElement).value).toContain("inv.txt");
    expect(screen.getByText("needs approval")).toBeInTheDocument();
    expect(screen.getByText("fallback: regex_invoice_extractor")).toBeInTheDocument();

    await userEvent.click(screen.getByLabelText(/Dry run/));
    await userEvent.click(screen.getByRole("button", { name: "Start run" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("content: field required");
    const sent = calls.find((c) => c.method === "POST");
    expect(sent?.headers.get("Idempotency-Key")).toMatch(/^[0-9a-f-]{36}$/);
    expect(sent?.body).toMatchObject({ dry_run: true, input: { document_name: "inv.txt" } });
  });

  it("rejects malformed JSON before calling the server", async () => {
    const calls = renderAt("/workflows/2", "editor", routes);
    const input = await screen.findByLabelText("Input (JSON)");
    await userEvent.clear(input);
    await userEvent.type(input, "not json");
    await userEvent.click(screen.getByRole("button", { name: "Start run" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("not valid JSON");
    expect(calls.some((c) => c.method === "POST")).toBe(false);
  });

  it("does not offer the run form to viewers", async () => {
    renderAt("/workflows/2", "viewer", routes);
    expect(await screen.findByText("Only editors and admins can start runs.")).toBeInTheDocument();
  });
});

describe("run detail", () => {
  it("shows the timeline with retries, fallback and errors", async () => {
    renderAt("/runs/3", "viewer", {
      "GET /api/v1/runs/3": {
        id: 3,
        workflow_id: 2,
        workflow_name: "Invoice extraction",
        version_no: 1,
        status: "dead_letter",
        trigger_type: "manual",
        mode: "sandbox",
        idempotency_key: null,
        error: "helpdesk API returned 503",
        error_step_id: "flag_large",
        llm_calls: 1,
        tokens_used: 0,
        cost_usd: 0,
        created_by: 2,
        replay_of_run_id: null,
        replay_from_step: null,
        created_at: "2026-12-14T10:00:00Z",
        started_at: "2026-12-14T10:00:00Z",
        finished_at: "2026-12-14T10:01:00Z",
        input: { document_name: "inv.txt" },
        approvals: [],
        steps: [
          { id: 1, step_id: "extract", position: 0, attempt: 1, status: "succeeded", inputs: null, output: { total: 10 }, error: null, error_kind: null, used_fallback: true, started_at: "2026-12-14T10:00:00Z", finished_at: null, duration_ms: 40 },
          { id: 2, step_id: "flag_large", position: 1, attempt: 3, status: "dead_letter", inputs: null, output: null, error: "helpdesk API returned 503", error_kind: "transient", used_fallback: false, started_at: "2026-12-14T10:00:00Z", finished_at: null, duration_ms: 1500 },
        ],
      },
    });
    expect(await screen.findByText("attempt 3", { exact: false })).toBeInTheDocument();
    expect(screen.getByText("fallback")).toBeInTheDocument();
    expect(screen.getByText("1.5 s")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Replay" })).not.toBeInTheDocument(); // viewer
    expect(screen.getByRole("button", { name: "Download report" })).toBeInTheDocument();
  });
});

describe("audit", () => {
  it("is linked and readable for admins only", async () => {
    renderAt("/audit", "admin", {
      "GET /api/v1/audit": {
        items: [
          { id: 9, created_at: "2026-12-14T10:00:00Z", actor_email: null, action: "action.executed", entity_type: "run", entity_id: "3", details: { tool: "files.store_document" } },
        ],
        total: 1,
        page: 1,
        page_size: 50,
      },
    });
    expect(await screen.findByText("action.executed")).toBeInTheDocument();
    expect(screen.getByText("system")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Audit log" })).toBeInTheDocument();
  });

  it("tells non-admins it is restricted", async () => {
    renderAt("/audit", "editor", { "GET /api/v1/audit": { detail: "Forbidden" } }, { "GET /api/v1/audit": 403 });
    expect(await screen.findByText("The audit log is visible to admins only.")).toBeInTheDocument();
  });
});

describe("organization", () => {
  it("lets admins use the kill switch", async () => {
    const calls = renderAt("/settings", "admin", {
      "GET /api/v1/org": {
        organization_id: 1,
        name: "Northwind",
        paused: false,
        execution_paused_globally: false,
        allowed_scopes: ["compute", "write:ticket"],
        max_concurrent_runs: 5,
        daily_token_budget: 200000,
        daily_cost_budget_usd: 5,
      },
      "GET /api/v1/llm": { provider: "mock", model: "deterministic-v1", api_key_configured: false, deterministic_fallbacks: true, logs_prompt_content: false },
      "POST /api/v1/org/pause": {},
    });
    await userEvent.click(await screen.findByRole("button", { name: /Pause all execution/ }));
    await waitFor(() => expect(calls.some((c) => c.url === "/api/v1/org/pause")).toBe(true));
    expect(screen.getByText("deterministic-v1")).toBeInTheDocument();
  });
});

describe("guest demo", () => {
  it("offers read-only guest access on the sign-in page and shows the read-only banner", async () => {
    const calls = renderAt("/templates", null, {
      "GET /api/v1/auth/guest": { enabled: true },
      "POST /api/v1/auth/guest": { access_token: "g", token_type: "bearer", expires_in: 1800, organization_id: 1, role: "viewer" },
      "GET /api/v1/auth/me": me("viewer", { is_guest: true }),
      "GET /api/v1/templates": [],
    });
    await userEvent.click(await screen.findByRole("button", { name: "Enter the demo" }));
    expect(screen.queryByLabelText("Password")).toBeNull();
    expect(await screen.findByRole("note")).toHaveTextContent("Guest demo: read-only");
    expect(calls.some((c) => c.method === "POST" && c.url.endsWith("/auth/guest"))).toBe(true);
  });

  it("hides the guest button when the server has guest mode off", async () => {
    renderAt("/", null, { "GET /api/v1/auth/guest": { enabled: false } });
    expect(await screen.findByRole("button", { name: "Sign in" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /guest/ })).toBeNull();
  });
});
