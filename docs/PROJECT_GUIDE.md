# Agentic Business Workflow Automation: project guide

One page for anyone, technical or not: **what it does, how it works, every feature, and how to make your own copy for your requirements.** The technical details are in the [README](https://github.com/olapuwarmanikanth-dev/agentic-business-workflow-automation#readme).

## In one minute

AI automation of business processes where a person stays in control. AI reads and classifies (emails, invoices, tickets, documents); deterministic rules decide what happens; a person approves the exact action before anything is sent or written.

**Who it is for:** Operations, finance and support teams that handle repetitive emails, invoices and tickets.

## How it works

1. Something starts a run: a person, an inbox event, a schedule or a signed webhook.
2. AI steps read the input and return structured, schema-checked data (for example the invoice total).
3. Rules decide the next step (for example: total ≥ 1,000 → open a review ticket).
4. Before any action, an approver sees the tool, the target, the exact payload and the evidence, and approves or rejects it.
5. The action runs exactly once. Every step, approval and event is in the run report and the audit log.

## All features

| Feature | What it means |
|---|---|
| Six ready workflows | email triage, invoice extraction, support-ticket classification, meeting action items, document intake, weekly report |
| Versioned definitions | workflows are versioned JSON with limits on AI calls, tokens, cost and run time |
| Reliable engine | queue with leases, retries, dead-letter, cancellation, kill switch, replay that never repeats a side effect |
| Approvals | exact payload with its hash and evidence; exactly-once actions; no self-approval |
| Dry run and sandbox | actions are only recorded as "would execute" unless both run and integration are in sandbox mode |
| Triggers | manual, mock inbox, schedules, signed webhooks |
| AI layer | optional AI model or a deterministic mock; untrusted content treated as data; prompt-injection fixtures tested |
| Operations | dashboard, audit log, redacted logs, retention purge, metrics endpoint |
| Multi-tenant | organisations kept apart; admin, editor, approver, viewer roles |
| Guest demo | read-only guest sign-in on the live demo |

## Try it

- **Live demo:** https://wf-automation-web.onrender.com (free hosting: the first visit after a quiet period can take 30–60 seconds). Choose **Guest (read-only)** on the sign-in page; no password needed.
- **Animated video guide:** [English](https://olapuwarmanikanth-dev.github.io/project-guide/?p=workflow&lang=en) · [తెలుగు](https://olapuwarmanikanth-dev.github.io/project-guide/?p=workflow&lang=te) · [हिन्दी](https://olapuwarmanikanth-dev.github.io/project-guide/?p=workflow&lang=hi) · [தமிழ்](https://olapuwarmanikanth-dev.github.io/project-guide/?p=workflow&lang=ta) · [ಕನ್ನಡ](https://olapuwarmanikanth-dev.github.io/project-guide/?p=workflow&lang=kn)
- **Run it yourself:** follow [the README](https://github.com/olapuwarmanikanth-dev/agentic-business-workflow-automation#run-it). All sample data is fictional.

## Make your own copy for your requirements

### Option 1: no coding (about 5 minutes)

Open the [chat customizer for this app](https://olapuwarmanikanth-dev.github.io/project-guide/customize/?project=workflow) and describe what you need in English, Telugu, Hindi, Tamil or Kannada. It shows the plan, then builds your copy in your browser and downloads it as a ZIP. Nothing is uploaded.

It can change:

- the product name in the title, header, sign-in page and API
- the organisation name in the demo data
- the accent colours (checked for readable contrast)

### Option 2: with a developer (bigger changes)

1. Fork or clone https://github.com/olapuwarmanikanth-dev/agentic-business-workflow-automation.
2. Run it locally ([README](https://github.com/olapuwarmanikanth-dev/agentic-business-workflow-automation#run-it)) and run its tests, so you know the starting point works.
3. Change what you need:

| Requirement | Where |
|---|---|
| Write your own workflow | follow the definition format in [docs/workflow-model.md](workflow-model.md) |
| Change permissions of tools | organisation tool scopes, see [docs/security.md](security.md) |
| Use a real AI model | settings in `backend/.env.example`; the mock needs no key |
| Understand the design | [docs/architecture.md](architecture.md), [docs/api.md](api.md) |

4. Run the tests again before you use your copy.

**Before you use real data:** the demo uses only fictional data. Put real personal or company data in it only after your own security, privacy and legal checks.

## Licence

MIT: you may copy, change and use it, including commercially, as long as you keep the copyright and licence notice. See [LICENSE](../LICENSE).

Created and maintained by **Manikanth Olapuwar**: [LinkedIn](https://www.linkedin.com/in/manikanth-olapuwar-6aa813324) · [all projects](https://github.com/olapuwarmanikanth-dev)
