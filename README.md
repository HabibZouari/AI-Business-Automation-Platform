# Nexus AI — Business Automation & Intelligence Platform

Nexus AI combines three capabilities in one self-hosted platform:

1. **AI agents** (LangGraph) that read emails, documents and operational data, retrieve
   knowledge (RAG on pgvector) and act through permission-checked tools.
2. **Workflow automation** with **n8n** as the execution engine. Nexus manages, triggers and
   monitors n8n workflows and receives their execution events.
3. **Business intelligence**: dashboards, KPIs, anomaly detection and AI-written reports,
   all computed from real application data.

Sensitive actions (external emails, financial document approvals, high-impact workflows,
record updates) stop at a **human approval checkpoint** and only run after someone approves
them.

```
Incoming email ─▶ n8n intake ─▶ Email Agent (LLM) ─▶ PostgreSQL ─▶ approval if required
      ─▶ n8n executes the action (SMTP, …) ─▶ execution event ─▶ dashboard updates live
```

---

## Contents

- [Architecture](#architecture)
- [Quick start (local)](#quick-start-local)
- [Connecting services](#connecting-services)
- [The n8n workflow pack](#the-n8n-workflow-pack)
- [Using the platform](#using-the-platform)
- [Configuration](#configuration)
- [Security model](#security-model)
- [Development](#development)
- [Testing](#testing)
- [Deployment](#deployment)
- [Troubleshooting](#troubleshooting)
- [Known limitations](#known-limitations)

---

## Architecture

| Component | Technology | Responsibility |
|---|---|---|
| Frontend | React 19, TypeScript, Vite, Tailwind 4, Radix UI, Recharts | Management UI. No business logic, no credentials |
| API | FastAPI, SQLAlchemy 2, Alembic | Users, RBAC, agents, approvals, documents, knowledge, analytics, credentials, audit, event bus, n8n management |
| Workers | Celery + Redis | Agent runs, document processing/OCR, embeddings, n8n sync, schedules, anomaly scans, callbacks |
| Agents | LangGraph + PostgresSaver checkpointer | Reasoning, tool orchestration, approval interrupts, resume after crashes |
| Automation | n8n 2.x | External workflow execution (email intake, SMTP, report delivery, alerts, any n8n integration) |
| Data | PostgreSQL 16 + pgvector, Redis | Business data, checkpoints, embeddings; broker, rate limiting, realtime fan-out |

More detail (data model, API surface, communication contracts) is in
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md). Interactive API docs are served at
`/api/docs`.

**How the parts talk to each other**

- Nexus → n8n: n8n public REST API (`X-N8N-API-KEY`) for management, and webhook triggers
  authenticated with the `X-Nexus-Webhook-Secret` header (checked by n8n's Webhook nodes).
  Every triggerable workflow answers immediately with its `executionId`, so Nexus tracks
  the execution from the start.
- n8n → Nexus: `POST /api/v1/hooks/n8n/*`, authenticated by the same shared secret or by an
  HMAC signature (`X-Nexus-Signature` + `X-Nexus-Timestamp`).
- Waiting for AI: workflows send `$execution.resumeUrl` to Nexus and park on a *Wait* node.
  When the agent finishes, a worker POSTs the result to that URL (basic auth + n8n's
  signature). Nexus only ever calls n8n paths on the configured n8n host (SSRF guard).
- Failures: an n8n *Error Workflow* reports every failed execution to Nexus. Status is also
  synced by polling, so missed callbacks are corrected.

---

## Quick start (local)

**Prerequisites:** Docker Desktop (or Docker Engine + Compose v2.24+), ~6 GB free RAM,
Python 3 (only to generate secrets). An OpenAI API key **or** a local
[Ollama](https://ollama.com) install.

```bash
# 1. Create .env with fresh random secrets
python scripts/generate_secrets.py

# 2. Start everything (Postgres/pgvector, Redis, API, worker, beat, n8n, Mailpit, UI)
docker compose up -d --build

# 3. Open the UI and create the first (admin) account
#    http://localhost:3000
```

| Service | URL |
|---|---|
| Nexus UI | http://localhost:3000 |
| Nexus API / OpenAPI docs | http://localhost:8100/api/docs |
| n8n editor | http://localhost:5678 |
| Mailpit (catches all outgoing email locally) | http://localhost:8025 |

Host ports can be changed in `.env` (`NEXUS_WEB_PORT`, `NEXUS_API_PORT`, `N8N_PORT`,
`MAILPIT_PORT`).

Database migrations, LangGraph checkpoint tables, the five built-in agents and the default
approval rules are created automatically when the API starts.

---

## Connecting services

### 1. AI provider (required for agents)

*Integrations → AI provider* in the UI (stored encrypted), or `OPENAI_API_KEY` in `.env`.

| Provider | Settings |
|---|---|
| OpenAI | Provider `OpenAI`, API key, model e.g. `gpt-4o-mini`, embeddings `text-embedding-3-small` |
| Ollama (local) | Provider `OpenAI-compatible`, base URL `http://host.docker.internal:11434/v1`, model e.g. `llama3.2`, embeddings `nomic-embed-text` (`ollama pull nomic-embed-text`) |
| NVIDIA API catalog | Provider `OpenAI-compatible`, base URL `https://integrate.api.nvidia.com/v1`, an `nvapi-` key, model e.g. `nvidia/nemotron-3.5-super-vl-120b-a12b`. Keep embeddings local with **Embedding base URL** `http://host.docker.internal:11434/v1` + `nomic-embed-text` |
| vLLM / LM Studio / gateways | Provider `OpenAI-compatible`, their `/v1` base URL (+ key if needed) |

Press **Test connection**: it performs a real chat call and a real embedding call and
reports each result. Without an embedding model, knowledge search falls back to keyword
search and the UI says so.

### 2. n8n (required for workflows)

**Option A — local development helper** (creates the n8n owner account if n8n is fresh,
creates a *scoped* API key, stores it encrypted in Nexus and installs the workflow pack;
the key is never printed):

```bash
docker compose exec backend python -m app.cli n8n-bootstrap \
  --email you@yourcompany.com --password 'choose-a-strong-password'
```

This uses n8n's internal setup endpoints and is intended for local environments.

**Option B — manual (production):**

1. Open the n8n editor, create the owner account.
2. *Settings → n8n API → Create an API key* (scopes: workflows, executions, credentials, tags).
3. In Nexus: *Integrations → n8n automation engine* → base URL `http://n8n:5678`, paste the
   key, **Test connection**, **Save**.
4. *Workflows → Install workflow pack*.

### 3. Email

- **Outgoing (n8n workflows):** the pack creates an n8n SMTP credential named *Nexus SMTP*
  from the Nexus SMTP integration (default: Mailpit). For a real provider, edit that
  credential in n8n (host, port, user, password, TLS).
- **Outgoing (Nexus notifications):** *Integrations → Email (SMTP)*.
- **Incoming:** point your provider's inbound-email webhook (SendGrid Inbound Parse,
  Mailgun Routes, Postmark Inbound, or any JSON POST) at
  `https://<your-n8n>/webhook/nexus/email-inbound` with header
  `X-Nexus-Webhook-Secret: <NEXUS_WEBHOOK_SECRET>`. The intake workflow normalises all of
  these formats. Alternatively, add an IMAP credential in n8n and activate
  *Nexus · IMAP Mailbox Intake*.
- Set your own domains in *Settings → Internal email domains* (emails to other domains need
  approval) and the team mailbox in *Settings → Notification recipients*, then re-install
  the pack so the workflows use it.

### 4. Outbound webhooks (optional)

*Integrations → Outbound webhooks*: every Nexus event (or a selected subset) is POSTed to
your URLs with an HMAC-SHA256 signature over `timestamp.body`.

---

## The n8n workflow pack

Templates live in [`backend/n8n_pack/`](backend/n8n_pack) and are installed (or updated
idempotently) through the API. You can also download any workflow from the Workflows page
(**Export**) and import JSON definitions (**Import**).

| Workflow | Trigger | What it does |
|---|---|---|
| **Inbound Email Intake** | Webhook `nexus/email-inbound` | Normalise email → Nexus Email Agent (classification, extraction, DB update) → waits for the analysis → emails the team for high/urgent messages |
| **Action: Send Email** | Webhook `nexus/send-email` | Sends emails requested by agents (after approval when required) and reports the result |
| **Document Approval Routing** | Nexus event `document.processed` | Requests human approval for financial documents and emails the reviewer; flags documents with validation errors |
| **Scheduled Business Report** | Weekdays 08:00 + webhook | Collects metrics → Reporting Agent → emails the report |
| **Important Event Alert** | Nexus event `anomaly.detected` + webhook | Operations Agent assesses the event → alerts the team if warranted (high/critical always alert) |
| **Error Handler** | n8n error workflow | Reports every failed execution to Nexus |
| **IMAP Mailbox Intake** (optional) | IMAP | Polls a real mailbox and forwards to the intake |

Any other workflow you build in n8n with a webhook trigger appears in Nexus automatically,
can be run manually, subscribed to events, scheduled, or triggered by agents you permit.

---

## Using the platform

**Try the full flow in five minutes**

1. *Inbox → Send test email* (e.g. an urgent complaint from `someone@customer-company.com`).
   It is posted to the n8n intake webhook like a real provider would.
2. Watch it appear analysed (category, priority, entities, drafted reply, follow-up task).
   Mailpit receives the team notification for high/urgent emails.
3. If the agent decides to reply to the external customer, the run pauses: *Approvals*
   shows the exact email, the AI's reasoning and the rule that required approval.
4. Approve it → the agent resumes from its checkpoint → n8n sends the email (see Mailpit) →
   the execution and dashboard update live.

**Modules**

| Module | What you can do |
|---|---|
| Dashboard | Agents, workflows, executions, approvals, tasks, time saved (estimate), KPIs, activity |
| AI Agents | Create/configure agents (instructions, model, tools, permitted workflows, knowledge), enable/disable, run, orchestrate multi-agent tasks |
| Agent Runs | Every reasoning step, tool call (inputs/outputs), approval and token usage; cancel/retry |
| Knowledge Base | Collections, PDF/DOCX/TXT/MD ingestion, chunking + embeddings, retrieval tester per agent |
| Workflows | n8n connection, pack install, activate/deactivate, run, risk levels, export/import, executions with errors and re-run, event triggers, cron schedules |
| Inbox | Emails and their AI analysis, drafts, actions taken, re-analysis |
| Documents | Upload (OCR for scans), classification, extracted fields, validation, human correction, approve/reject, full-text search |
| Approvals | Pending queue, AI explanation, sources, decision history |
| Business Intelligence | Date-range metrics with period comparison, trends, workflow/agent performance, anomalies, custom KPIs, CSV datasets, AI reports (export MD/CSV/HTML/JSON) |
| Integrations / Settings | Credentials and tests, users & roles, approval rules, time-saved baselines, audit log |

**Roles:** `viewer` (read-only) · `operator` (run agents/workflows, upload, tasks) ·
`manager` (approvals, agent configuration, schedules) · `admin` (integrations, users,
approval rules, settings).

---

## Configuration

All configuration is environment-based (see [`.env.example`](.env.example)); values set in
*Integrations* override the environment defaults at runtime.

| Variable | Purpose |
|---|---|
| `NEXUS_SECRET_KEY` | JWT signing key (≥ 32 random chars) |
| `NEXUS_ENCRYPTION_KEY` | Fernet key encrypting stored credentials |
| `NEXUS_WEBHOOK_SECRET` | Shared secret between Nexus and n8n |
| `NEXUS_SECURE_COOKIES` | `true` behind HTTPS |
| `DATABASE_URL`, `REDIS_URL` | Infrastructure |
| `LLM_PROVIDER`, `OPENAI_API_KEY`, `OPENAI_BASE_URL`, `LLM_DEFAULT_MODEL`, `EMBEDDING_MODEL`, `EMBEDDING_BASE_URL` | AI provider defaults |
| `N8N_BASE_URL`, `N8N_API_KEY`, `N8N_ENCRYPTION_KEY` | n8n |
| `SMTP_*` | Nexus notification email |
| `NEXUS_RATE_LIMIT_PER_MINUTE`, `NEXUS_AUTH_RATE_LIMIT_PER_MINUTE`, `NEXUS_MAX_UPLOAD_MB` | Limits |

In `NEXUS_ENV=production` the API refuses to start with default secrets, a missing
encryption key or insecure cookies.

---

## Security model

- **Authentication:** Argon2 password hashing, 15-minute JWT access tokens kept in memory,
  rotating refresh tokens in `HttpOnly; SameSite=Strict` cookies; refresh-token reuse
  revokes every session of that user.
- **Authorization:** role checks on every endpoint; approval decisions require the role
  configured on the rule.
- **Credentials:** encrypted at rest, write-only through the API (the UI only sees
  "stored"/"not set"), never in frontend code; secrets are redacted from logs.
- **Agents:** can only call tools assigned to them; arguments are schema-validated;
  approval rules are enforced server-side; knowledge retrieval is filtered to the
  collections assigned to the agent; agents can trigger only workflows they are permitted
  to use; loop and delegation-depth limits.
- **Untrusted content:** emails, documents and retrieved passages are wrapped as untrusted
  data (spoofed closing tags are neutralised); the Email Agent flags injection attempts.
  Protection does not rely on the prompt: permissions and approvals are enforced in code.
- **Ground truth:** every run records *verified actions* from the tool log, so the UI shows
  what actually happened rather than what the model claimed.
- **Webhooks:** shared secret (constant-time compare) or HMAC with a 5-minute replay window;
  separate rate limits; resume callbacks restricted to n8n webhook paths on the configured
  host.
- **Uploads:** size limits, file type detected from magic bytes, random storage names
  outside the web root.
- **Audit log:** logins, configuration changes, agent runs, workflow triggers, approvals,
  document corrections, with actor and IP.

---

## Development

```bash
# Backend: run the API locally against the Compose databases
docker compose up -d postgres redis
cd backend && pip install -r requirements-dev.txt
DATABASE_URL=postgresql+psycopg://nexus:<password>@localhost:5433/nexus \
REDIS_URL=redis://localhost:6379/0 uvicorn app.main:app --reload

# Frontend dev server with hot reload (proxies /api to the backend on :8100)
cd frontend && npm install && npm run dev        # http://localhost:5173

# New database migration after changing models
docker compose run --rm -v "$PWD/backend:/app" backend alembic revision --autogenerate -m "describe change"
```

Project layout:

```
backend/
  app/agents/        LangGraph graphs, runtime, tool catalog, schemas
  app/api/routes/    REST + WebSocket endpoints (hooks.py = n8n → Nexus)
  app/services/      business logic (workflows, documents, knowledge, metrics, approvals…)
  app/workers/       Celery app and tasks
  alembic/           migrations
  n8n_pack/          importable n8n workflow templates
  tests/             pytest suite (real Postgres + pgvector)
frontend/src/        React app (pages, components, API client, realtime)
docs/ARCHITECTURE.md design reference
scripts/             secrets generation, backup, restore
```

---

## Testing

```bash
# Backend: 66 tests against real PostgreSQL/pgvector and Redis (a separate *_test database)
docker compose run --rm --no-deps -v "$PWD/backend:/app" backend test

# Frontend: type-check, unit tests, production build
cd frontend && npm run typecheck && npm test && npm run build
```

The backend suite covers authentication and session rotation, RBAC, agent tool loops,
permission refusal, argument validation, loop limits, approval interrupt/resume/reject,
transient-failure retry from checkpoints, the email/document/reporting/orchestrator graphs,
RAG authorization, OCR, validation rules, metrics, anomaly detection, n8n hooks and
signatures, workflow triggering, schedules, BI endpoints, credential secrecy and the
WebSocket channel. External HTTP services (n8n) and the LLM are replaced by test doubles
**only in tests**; CI runs both suites (`.github/workflows/ci.yml`).

The full stack was additionally validated end-to-end against a real n8n 2.49 instance, a
real local LLM (Ollama `llama3.2` + `nomic-embed-text`) and Mailpit: email intake →
analysis → urgent notification; agent email → approval → n8n SMTP delivery; failure →
error workflow → recorded error; scheduled report; event alert; invoice upload →
extraction → n8n approval routing → approval in the browser.

---

## Deployment

1. Provision a host with Docker, point DNS for the UI and n8n at it.
2. `python scripts/generate_secrets.py`, then edit `.env`: `NEXUS_PUBLIC_URL`,
   `NEXUS_CORS_ORIGINS`, `N8N_PUBLIC_URL` (public n8n URL, used in resume URLs),
   `N8N_PUBLIC_HOST`, SMTP and AI provider settings.
3. Start with the production overrides (no dev dependencies, no database port, secure
   cookies, Mailpit disabled):

   ```bash
   docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build
   ```

4. Put a TLS reverse proxy in front of `frontend:80` (UI + API + WebSocket on one origin)
   and `n8n:5678`. Only these two need to be public; inbound email providers call the n8n
   webhook URL.
5. Connect n8n with Option B above and install the workflow pack.
6. Schedule backups:

   ```bash
   ./scripts/backup.sh /var/backups/nexus      # both databases + uploaded files
   ./scripts/restore.sh /var/backups/nexus <timestamp>
   ```

**Scaling:** run more `worker` replicas (`docker compose up -d --scale worker=3`) for agent
and document throughput; `API_WORKERS` controls API processes. Run exactly one `beat`.

**Upgrades:** rebuild images; migrations run automatically at API start (`alembic upgrade
head`). Back up first.

**Rotating the webhook secret:** change `NEXUS_WEBHOOK_SECRET`, restart, then *Update
workflow pack* (it updates the n8n credentials).

---

## Troubleshooting

| Symptom | Check |
|---|---|
| Agents fail with "No AI provider is configured" | Integrations → AI provider → Test connection |
| Workflows page says n8n unreachable / API key missing | n8n container running? Integrations → n8n |
| `Test email` returns 409 | Install the workflow pack; the intake workflow must be active |
| Executions stuck in *waiting* | Integration logs for `resume_callback`; the worker must reach `N8N_BASE_URL` |
| Knowledge sources "partial" | No embedding model configured/reachable: keyword search only |
| Scanned PDFs have no text | OCR requires `tesseract-ocr` (included in the backend image) |
| Port 8000 already in use | Nexus uses `NEXUS_API_PORT` (default 8100) |

Logs: `docker compose logs -f backend worker` (JSON, secrets redacted). n8n execution
details: links in each Nexus execution open the execution in the n8n editor.

---

## Known limitations

- Small local models (≈3B parameters) follow tool-use and structured-output instructions
  less reliably than hosted models. Nexus compensates (schema validation, corrective
  retries, deterministic validation and alert policies, verified-action tracking), but use a
  capable model in production.
- Time saved is an **estimate** from configured per-task baselines and is labelled as such.
- Anomaly detection needs at least `min_points` days of real history per metric before it
  reports anything.
- The `n8n-bootstrap` helper uses n8n's internal (non-public) setup endpoints; use the manual
  API-key setup for production.
