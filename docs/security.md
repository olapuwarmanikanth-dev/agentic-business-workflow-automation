# Security Model, Threat Model and Tool Permissions

## Tool permission model

Every tool in the registry declares:

| Property | Example |
|---|---|
| `name` | `email.send` |
| `description` | "Send an email from the shared support mailbox" |
| `input_schema` | Pydantic model with `extra="forbid"`, typed fields and length limits |
| `scope` | `send:email` |
| `side_effect` | `true`, which means approval is always required |
| `timeout_seconds` | 10 |

Scopes:

| Scope | Side effect | Tools |
|---|---|---|
| `compute` | no | `compute.render_template` (`$placeholder` substitution only, no code) |
| `read:email` | no | `email.read_message` |
| `read:crm` | no | `crm.find_contact` |
| `read:files` | no | `files.read_document` |
| `read:tickets` | no | `ticketing.weekly_stats` |
| `write:ticket` | yes | `ticketing.create_ticket`, `ticketing.update_ticket` |
| `send:email` | yes | `email.send` |
| `write:crm` | yes | `crm.update_contact` |
| `issue:refund` | yes | `crm.issue_refund` (mock) |
| `write:files` | yes | `files.store_document` |
| `delete:files` | yes | `files.delete_document` |

A tool call is executed only when all of these hold:

1. The tool exists in the registry. There is no dynamic tool loading and no shell, SQL, URL-fetch or code-execution tool at all.
2. Its scope is in the workflow version's `permissions`, and in the organization's allowed scopes.
3. If the tool name comes from an agent's recommendation, it is in the step's `allowed_tools`.
4. The arguments validate against the tool's schema. Unknown fields are errors.
5. If `side_effect` is true: the integration is not in `dry_run` mode, and an approver approved this exact payload. The executed payload is the approved one, byte for byte.

## Threat model

| Threat | Mitigation |
|---|---|
| Cross-tenant data access | Every table that holds tenant data has `organization_id`. All lookups go through a helper that filters by the caller's organization; an object from another organization returns 404, not 403. Tested per endpoint |
| Privilege misuse | Roles per membership: `admin`, `editor` (build and publish), `approver` (decide approvals), `viewer`. Approvers cannot approve runs they triggered unless they are admin (configurable) |
| Prompt injection in email, document or web content | Content is passed to the model only as a JSON data field and never inside instructions. The model has no tools. Outputs are schema-validated. A recommended action is limited by `allowed_tools` and still needs approval. Test fixtures contain injection attempts |
| Model invents a tool or argument | Unknown tool → the step fails with "tool not allowed". Extra or invalid arguments → validation error. Neither is retried as a transient error |
| Unapproved side effect | Side-effect tools cannot run without an approval row in state `approved` that references the exact payload hash. Default mode is `dry_run` |
| Duplicate side effects (retries, crashes, duplicate webhooks) | Idempotency key per run step, enforced by a unique constraint in the connector tables; webhook delivery ID deduplication; runs resume at the first unfinished step |
| Forged or replayed webhooks | HMAC-SHA256 over `timestamp.body`. The key is derived from `WEBHOOK_MASTER_SECRET`, the organization slug and the workflow key, and is never stored. Timestamp window of 5 minutes (`WEBHOOK_TOLERANCE_SECONDS`); constant-time compare; delivery-ID dedupe; 256 KiB body cap; rate limit. Every authentication failure (bad or missing signature, stale timestamp, unknown organization or workflow) returns the same 401, so the endpoint does not reveal what exists |
| Runaway cost or loops | Linear steps (no loops); retry cap 5; per-run limits on LLM calls, tokens, cost and duration; per-org daily token and cost budgets and a concurrency cap; kill switch |
| Secret leakage | Secrets only come from environment variables. Tables hold `credentials_metadata` (name, env var reference, last-rotated), never values. The UI and API never return secret values. Logs redact emails, phone numbers, card-like numbers, bearer tokens and API keys |
| Password guessing | argon2 hashes and a login rate limit |
| XSS and token theft | React escaping, CSP and security headers on the API, short-lived JWT |
| Data retention | `python -m app.cli purge [--days N] [--dry-run]` scrubs the content of finished runs older than `RETENTION_DAYS`: run input, step inputs and outputs, approval payloads and evidence, connector-ledger bodies, sandbox email bodies and file contents. Statuses, timings, usage, payload hashes, ledger keys (exactly-once) and audit events stay. Unfinished runs are never touched |
| Operational metrics leaking tenant data | `GET /metrics` is off unless `METRICS_TOKEN` is set, needs that bearer token (a user JWT does not work) and exposes only platform-wide counts, no names, emails or content |

## Known limitations

- There are no real connectors: email, CRM, ticketing and files are mocks with sandbox tables, and `live` mode does not exist.
- The rate limiter is in-memory, so it only works for a single API instance.
- The webhook signing key is shown only through a server-side CLI command (`python -m app.cli webhook-secret <org_slug> <workflow_key>`), never in the UI or API.
- Retention runs when an operator calls the purge command (or a scheduler such as a cron job does); there is no built-in timer.

## Client address for rate limits

Rate limits (sign-in, webhooks) are counted per client address. A client can send any
`X-Forwarded-For` header, and Render's proxy appends to that header instead of replacing it, so
the left-most entries are chosen by the client. The address is therefore taken from the right:
with `TRUSTED_PROXY_HOPS=n`, it is the n-th entry from the right, the one written by the
outermost proxy we trust (`app/core/client_ip.py`). With `0`, the default, the header is ignored and the TCP
peer is used. A header that is too short or holds something that is not an IP address puts the
request in one shared bucket, so forged values never earn a fresh limit. Tests:
`tests/test_guest_and_client_ip.py` (forged, multiple, malformed and IPv6 values; repeated failed sign-ins).

Deployment dependency: **the hop count on Render is not verified.** Render does not document
how many entries its edge (Cloudflare, then Render's load balancer) appends to
`X-Forwarded-For`. One unofficial test observed two appended entries after the client, which
would mean `3`. `render.yaml` sets `2` as the fail-safe lower bound until a header check on the
deployed service settles it. If the true count is higher, clients behind the same Cloudflare
edge share one bucket, but forged headers still cannot reset the limit. A value higher than the
true count would let forged headers through again, so never raise it without the check. The
check: deploy a header echo, read the real `X-Forwarded-For`, set the count, then send failed
sign-ins with a different forged `X-Forwarded-For` each time and confirm they are still refused
with 429, and that two different networks are limited separately.

## Read-only guest demo

`GUEST_DEMO_ENABLED=true` replaces the sign-in form with a demo picker ("Guest (read-only)", then "Enter the demo"; other roles are listed but locked, and `?password=1` still shows the password form). It signs the
visitor in, without a password, as the existing `viewer@demo.local` account. The server refuses it unless
that account is a viewer in every organization it belongs to, and the token carries a `guest` claim. For a guest token the
auth dependency refuses every method other than GET, HEAD and OPTIONS with 403. No workflow can be created, run or approved, and no connector is called,
before any route runs, so the limit does not depend on hidden buttons. Turning guest mode off,
or pointing `GUEST_DEMO_EMAIL` at another account, invalidates guest tokens at once. Guest
sign-ins are limited to 20 per minute per client. Admin-only reads stay closed through the
role. Off by default; the sample data it shows is synthetic.
