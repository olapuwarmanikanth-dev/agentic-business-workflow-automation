import { expect, type Page, test } from "@playwright/test";
import { readFileSync } from "node:fs";
import path from "node:path";
import { DEMO_PASSWORD } from "../playwright.config";

// The README screenshots are produced by this suite, not edited by hand.
const shots = path.resolve(import.meta.dirname, "../../docs/screenshots");
const shot = (page: Page, name: string) => page.screenshot({ path: `${shots}/${name}.png`, fullPage: true });

async function login(page: Page, email: string) {
  await page.goto("/login");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(DEMO_PASSWORD);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("heading", { name: "Dashboard" })).toBeVisible();
}

async function logout(page: Page) {
  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(page.getByLabel("Email")).toBeVisible();
}

/** Approve the pending approval for `tool`, reloading until the worker has requested it. */
async function approve(page: Page, tool: string, screenshot?: string) {
  await page.goto("/approvals");
  const card = page.getByRole("article").filter({ hasText: tool });
  await expect(async () => {
    await page.reload();
    await expect(card).toBeVisible({ timeout: 1_000 });
  }).toPass({ timeout: 30_000 });
  await expect(card.getByText("The tool runs with exactly this payload")).toBeVisible();
  await card.getByLabel(/Reason/).fill("Checked against the source invoice");
  if (screenshot) await shot(page, screenshot);
  await card.getByRole("button", { name: "Approve" }).click();
  await expect(card).toBeHidden();
}

test("invoice: template → run → two approvals → sandbox side effects → audit", async ({ page }) => {
  // Editor creates the workflow from a template and starts a sandbox run with the sample invoice.
  await login(page, "editor@demo.local");
  await page.getByRole("link", { name: "Templates" }).click();
  await expect(page.getByRole("article")).toHaveCount(6);
  await shot(page, "01-templates");
  await page.getByRole("article").filter({ hasText: "Invoice" }).getByRole("button", { name: "Use template" }).click();
  await expect(page.getByRole("heading", { name: "Run now" })).toBeVisible();
  await expect(page.getByLabel("Input (JSON)")).toHaveValue(/INV-2026-0042/);
  await expect(page.getByText("needs approval").first()).toBeVisible();
  await shot(page, "02-workflow-detail");
  await page.getByRole("button", { name: "Start run" }).click();
  await expect(page).toHaveURL(/\/runs\/\d+$/);
  const runUrl = page.url();
  // The worker extracts the invoice, then stops before the first side effect.
  await expect(page.getByRole("heading", { level: 1 })).toContainText("waiting approval");
  await expect(page.getByText("extract", { exact: true })).toBeVisible();
  await shot(page, "03-run-waiting-approval");
  await logout(page);

  // Approver approves the exact payloads: first the file, then the large-invoice ticket.
  await login(page, "approver@demo.local");
  await approve(page, "files.store_document", "04-approval-exact-payload");
  await approve(page, "ticketing.create_ticket");
  await logout(page);

  // The run finished and the mock connectors received exactly one file and one new ticket.
  await login(page, "viewer@demo.local");
  await page.goto(runUrl);
  await expect(page.getByRole("heading", { level: 1 })).toContainText("succeeded");
  await shot(page, "05-run-succeeded");
  const [report] = await Promise.all([
    page.waitForEvent("download"),
    page.getByRole("button", { name: "Download report" }).click(),
  ]);
  expect(report.suggestedFilename()).toMatch(/^run-\d+-report\.json$/);
  const parsed = JSON.parse(readFileSync(await report.path(), "utf-8")) as { run: { status: string } };
  expect(parsed.run.status).toBe("succeeded");
  await page.getByRole("link", { name: "Connectors & sandbox" }).click();
  const tickets = page.getByRole("table", { name: "Sandbox tickets" });
  await expect(tickets.getByRole("row")).toHaveCount(1 + 5); // header + 4 seeded + 1 from the run
  await expect(tickets).toContainText("Large invoice needs review");
  await shot(page, "06-sandbox-connectors");
  await page.getByRole("tab", { name: "Files" }).click();
  const files = page.getByRole("table", { name: "Sandbox files" });
  await expect(files.getByRole("row")).toHaveCount(2);
  await expect(files).toContainText("INV-2026-0042");
  await expect(page.getByRole("link", { name: "Audit log" })).toHaveCount(0);
  await logout(page);

  // Admin sees both executed actions and both approvals in the audit log.
  await login(page, "admin@demo.local");
  await page.getByRole("link", { name: "Audit log" }).click();
  await page.getByLabel("Action").selectOption("action.");
  await expect(page.getByRole("cell", { name: "action.executed" })).toHaveCount(2);
  await page.getByLabel("Action").selectOption("approval.");
  await expect(page.getByRole("cell", { name: "approval.approved" })).toHaveCount(2);
  await page.getByLabel("Action").selectOption("");
  await expect(page.getByRole("cell", { name: "action.executed" })).toHaveCount(2);
  await shot(page, "07-audit-log");
  await page.getByRole("link", { name: "Dashboard" }).click();
  await expect(page.getByText("Success rate").locator("..")).toContainText("100%");
  await shot(page, "08-dashboard");
});

test("rejecting an approval stops the run without a side effect", async ({ page }) => {
  await login(page, "editor@demo.local");
  await page.getByRole("link", { name: "Workflows" }).click();
  await page.getByRole("link", { name: /Invoice/ }).first().click();
  await page.getByRole("button", { name: "Start run" }).click();
  await expect(page.getByRole("heading", { level: 1 })).toContainText("waiting approval");
  const runUrl = page.url();
  await logout(page);

  await login(page, "approver@demo.local");
  await page.goto("/approvals");
  const card = page.getByRole("article").filter({ hasText: "files.store_document" });
  await card.getByRole("button", { name: "Reject" }).click();
  await expect(card.getByRole("alert")).toContainText("Give a reason");
  await card.getByLabel(/Reason/).fill("Duplicate of an invoice already filed");
  await card.getByRole("button", { name: "Reject" }).click();
  await expect(card).toBeHidden();
  await page.goto(runUrl);
  await expect(page.getByRole("heading", { level: 1 })).toContainText("rejected");
  await expect(page.getByText(/Stopped at file_summary/)).toContainText("Duplicate of an invoice already filed");
  // No side effect: the sandbox still holds only the file from the first test.
  await page.getByRole("link", { name: "Connectors & sandbox" }).click();
  await page.getByRole("tab", { name: "Files" }).click();
  await expect(page.getByRole("table", { name: "Sandbox files" }).getByRole("row")).toHaveCount(2);
});

test("dry run records the action but sends nothing", async ({ page }) => {
  await login(page, "editor@demo.local");
  await page.getByRole("link", { name: "Workflows" }).click();
  await page.getByRole("link", { name: /Invoice/ }).first().click();
  await page.getByLabel(/Dry run/).check();
  await page.getByRole("button", { name: "Start run" }).click();
  await expect(page.getByRole("heading", { level: 1 })).toContainText("succeeded");
  await expect(page.getByText(/Dry run: side effects were recorded/)).toBeVisible();
});

test("signs in and navigates on a phone @mobile", async ({ page }) => {
  await login(page, "viewer@demo.local");
  await page.getByRole("button", { name: "Menu" }).click();
  await page.getByRole("link", { name: "Runs" }).click();
  await expect(page.getByRole("heading", { name: "Runs" })).toBeVisible();
  await expect(page.getByRole("link", { name: /#\d+/ }).first()).toBeVisible();
  await shot(page, "09-mobile-runs");
});
