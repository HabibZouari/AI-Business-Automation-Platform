# Nexus AI — Architecture

This document is the Phase 1 design reference. It describes how the system is split, how
the pieces talk to each other, the data model, the API surface and the configuration.

## 1. Responsibilities

| Component | Owns |
|-----------|------|
| **Nexus API** (FastAPI) | Users, auth, RBAC, agents, approvals, documents, knowledge, analytics, credentials, audit log, event bus, n8n management |
| **Nexus workers** (Celery) | Agent runs (LangGraph), document processing, embeddings, n8n sync, scheduled triggers, anomaly detection, outbound callbacks |
| **LangGraph** | Agent reasoning, tool orchestration, state persistence (Postgres checkpointer), approval interrupts |
| **n8n** | External workflow execution: email intake, sending email, report delivery, alerting, service-to-service automation |
| **PostgreSQL + pgvector** | All business data, LangGraph checkpoints, vector embeddings (n8n uses its own database on the same server) |
| **Redis** | Celery broker/result backend, rate limiting, WebSocket fan-out (pub/sub) |
| **Frontend** (React) | Presentation only. All business logic lives in the API |

```
                  ┌──────────────┐  REST + WS   ┌───────────────┐
  Browser ───────▶│  Frontend    │─────────────▶│  Nexus API    │──┐
                  │ (nginx/Vite) │              │  (FastAPI)    │  │ SQL
                  └──────────────┘              └──────┬────────┘  ▼
                                                  Celery│ ▲    ┌──────────────┐
                                                  queue ▼ │pub │ Postgres +   │
  Email provider ──▶ n8n webhook ──HTTP──▶ /hooks/n8n ┌──────────┐ │ pgvector     │
           ▲            │  ▲                          │ Workers  │─▶└──────────────┘
           │            │  └──── webhook trigger ─────│ LangGraph│
           └─ SMTP ◀────┘       (signed header)       └──────────┘
```

## 2. Communication contracts

### Nexus → n8n
* **Management**: n8n public REST API (`/api/v1`) with `X-N8N-API-KEY` — list/import/export
  workflows, activate/deactivate, read executions, create credentials.
* **Triggering**: `POST {N8N_WEBHOOK_BASE}/webhook/<path>` with header
  `X-Nexus-Webhook-Secret`. Every Nexus-triggerable workflow starts with
  `Webhook → Respond to Webhook({executionId})`, so Nexus records the n8n execution id
  immediately and keeps syncing its status.
* **Resuming**: workflows that need an AI result send `$execution.resumeUrl` to Nexus and
  park on a `Wait` node; Nexus POSTs the result to that URL when the agent finishes.

### n8n → Nexus
* `POST /api/v1/hooks/n8n/*` authenticated by `X-Nexus-Webhook-Secret` (constant-time
  compare) or `X-Nexus-Signature: sha256=<HMAC(body)>` + `X-Nexus-Timestamp` (5 min window).
* An n8n **Error Workflow** reports every failed execution to
  `/hooks/n8n/execution-events`.

### Event bus
`emit_event(type, payload)` stores an `events` row, publishes it on Redis (WebSocket fan-out
to browsers) and dispatches it to every enabled `event_subscriptions` row (event type → n8n
workflow webhook). Event types: `email.received`, `email.analyzed`, `document.processed`,
`approval.requested`, `approval.decided`, `agent_run.completed`, `agent_run.failed`,
`workflow_execution.failed`, `anomaly.detected`, `report.generated`.

## 3. The core end-to-end flow

```
1  Email provider / test sender ──POST──▶ n8n "Inbound Email Intake" webhook
2  n8n normalizes the message ──POST /hooks/n8n/emails (+resumeUrl)──▶ Nexus  (n8n waits)
3  Nexus stores EmailMessage, starts the Email Agent run (Celery)
4  LangGraph: analyze (structured EmailAnalysis, may search knowledge base)
             → persist analysis (DB) → resume n8n (priority, category, summary)
             → act: tool loop (create_task, draft reply, send_email, trigger_workflow…)
5  send_email to external recipient matches an approval rule
             → Approval row + graph interrupt (run = awaiting_approval) → WS + notification
6  n8n (resumed) notifies the ops mailbox when priority is high/urgent
7  Human approves in the Approval Center → worker resumes the graph from its checkpoint
8  Tool executes by triggering n8n "Nexus Action: Send Email" webhook → SMTP send
9  n8n callback / execution sync marks the WorkflowExecution success|error
10 Dashboard metrics and activity update live over WebSocket
```

## 4. Agent architecture (LangGraph)

* **Templates**: `email`, `document`, `reporting`, `operations`, `custom`. A template
  defines the graph shape, default tools and output schema. Agents are DB rows created
  from a template and configured by users (instructions, model, tools, knowledge
  collections, limits, enabled flag).
* **Graphs**
  * Tool loop (`reporting`, `operations`, `custom`): `agent ⇄ tools → finalize`.
  * Email: `analyze → persist → act(tool loop) → finalize`.
  * Document: `load_text → classify → extract → validate → persist → route`.
  * Orchestrator: `plan(route to agents) → delegate* → synthesize`.
* **Tools** are registered in a server-side catalog with a pydantic argument schema, a
  risk level and a permission scope. The tools node only executes tools that are both in
  the catalog and assigned to the agent; arguments are validated before execution.
* **Approvals**: before executing a tool the approval policy is evaluated. If a rule
  matches, an `Approval` is created (idempotent per tool call) and the node calls
  `interrupt()`. The checkpoint is stored by `PostgresSaver`; approving resumes with
  `Command(resume=decision)`.
* **Idempotency**: every tool execution is stored in `agent_steps` keyed by
  `(run_id, tool_call_id)`; re-executed nodes after resume reuse stored results.
* **Loop control**: `max_steps` per agent + LangGraph `recursion_limit`; a run that hits
  the limit is finalized with status `failed` and reason `step_limit`.
* **Untrusted content**: email bodies, documents and retrieved chunks are wrapped in
  `<untrusted_content>` blocks; the system prompt forbids following instructions inside
  them, and enforcement does not rely on the prompt — permissions are checked server-side.
* **Retries**: LLM calls retry transient errors (exponential backoff); tool failures are
  returned to the model as tool errors; worker crashes are retried by Celery.

## 5. Data model (PostgreSQL)

| Table | Key columns |
|-------|-------------|
| `users` | email, full_name, hashed_password, role(admin/manager/operator/viewer), is_active |
| `sessions` | user_id, refresh_token_hash, expires_at, revoked_at, user_agent, ip |
| `agents` | slug, name, description, role, template, instructions, model, temperature, tools[], max_steps, enabled, config |
| `agent_knowledge` | agent_id ↔ collection_id (authorization for RAG) |
| `agent_runs` | agent_id, status, trigger, input, output, error, steps_count, tokens, parent_run_id, callback_url, timings |
| `agent_steps` | run_id, seq, type(llm/tool/approval/system), tool_name, tool_call_id, input, output, status, duration |
| `email_messages` | message_id, from/to, subject, body, received_at, category, priority, sentiment, summary, entities, requires_response, suggested_reply, status, agent_run_id |
| `documents` | filename, mime, size, storage_path, sha256, status, doc_type, text, ocr_used, extracted_data, validation_issues, confidence, review fields |
| `knowledge_collections`, `knowledge_sources`, `knowledge_chunks` | chunk content, `embedding vector(1536)`, `tsv tsvector`, embedding_model |
| `workflows` | n8n_workflow_id, name, active, tags, webhook_path, risk_level, description, definition, synced_at |
| `workflow_executions` | workflow_id, n8n_execution_id, status, source, correlation_id, input, error, started/finished, retry_of |
| `event_subscriptions` | event_type, workflow_id, enabled, filter |
| `events` | type, payload, source, created_at |
| `schedules` | name, cron, timezone, target_type(workflow/agent), target_id, payload, enabled, last/next_run |
| `approvals` | action_type, title, summary, reasoning, payload, source_refs, status, rule_id, requested_by_run, decided_by, decision_note, expires_at |
| `approval_rules` | name, action_type, conditions(json), required_role, enabled, priority |
| `tasks` | title, description, status, priority, due_date, source, agent_run_id, assignee_id |
| `notifications` | user_id(nullable=broadcast), title, body, severity, link, read_at |
| `integrations` | kind, name, config(json), secrets(encrypted), status, last_checked_at, last_error |
| `integration_logs` | integration_id, action, success, message, duration_ms |
| `reports` | title, period_start/end, metrics(json), narrative, recommendations, agent_run_id |
| `kpis` | name, metric, aggregation, target, direction, dataset_id, column, filters |
| `datasets`, `dataset_rows` | uploaded business CSVs (rows as jsonb) for custom KPIs |
| `app_settings` | key/value (e.g. time-saved baselines, internal email domains) |
| `audit_logs` | actor_type, actor_id, action, resource_type, resource_id, details, ip |

LangGraph tables (`checkpoints`, `checkpoint_writes`, …) are created by `PostgresSaver.setup()`.

## 6. API surface (`/api/v1`)

| Area | Endpoints |
|------|-----------|
| Auth | `POST /auth/setup` (first admin), `POST /auth/login`, `POST /auth/refresh`, `POST /auth/logout`, `GET /auth/me` |
| Users | `GET/POST /users`, `PATCH/DELETE /users/{id}` |
| Dashboard | `GET /dashboard/summary`, `GET /dashboard/activity` |
| Agents | CRUD `/agents`, `GET /agents/tools`, `GET /agents/templates`, `POST /agents/{id}/run`, `POST /agents/orchestrate` |
| Runs | `GET /runs`, `GET /runs/{id}` (with steps), `POST /runs/{id}/cancel` |
| Emails | `GET /emails`, `GET /emails/{id}`, `POST /emails/test` (sends through n8n intake) |
| Workflows | `GET /workflows`, `POST /workflows/sync`, `POST /workflows/install-pack`, `POST /workflows/{id}/activate|deactivate|trigger`, `GET /workflows/{id}/export`, `POST /workflows/import`, `PATCH /workflows/{id}` |
| Executions | `GET /executions`, `GET /executions/{id}`, `POST /executions/{id}/rerun` |
| Events | `GET /events`, CRUD `/event-subscriptions` |
| Schedules | CRUD `/schedules`, `POST /schedules/{id}/run` |
| Documents | `POST /documents` (upload), `GET /documents`, `GET /documents/{id}`, `GET /documents/search`, `PATCH /documents/{id}/extraction`, `POST /documents/{id}/review`, `POST /documents/{id}/reprocess`, `GET /documents/{id}/file` |
| Knowledge | CRUD `/knowledge/collections`, `POST /knowledge/collections/{id}/sources`, `DELETE /knowledge/sources/{id}`, `POST /knowledge/search` |
| Approvals | `GET /approvals`, `GET /approvals/{id}`, `POST /approvals/{id}/decide`, CRUD `/approval-rules` |
| Analytics | `GET /analytics/overview`, `/analytics/workflows`, `/analytics/agents`, `/analytics/timeseries`, `/analytics/anomalies`, CRUD `/kpis`, `GET /kpis/values`, datasets upload |
| Reports | `GET /reports`, `POST /reports/generate`, `GET /reports/{id}`, `GET /reports/{id}/export?format=md|csv|json` |
| Tasks | CRUD `/tasks` |
| Integrations | `GET /integrations`, `PUT /integrations/{kind}`, `POST /integrations/{kind}/test`, `GET /integrations/{kind}/logs` |
| Settings / audit | `GET/PUT /settings`, `GET /audit-logs`, `GET/POST /notifications` |
| Hooks (n8n) | `POST /hooks/n8n/emails`, `/hooks/n8n/execution-events`, `GET /hooks/n8n/metrics`, `POST /hooks/n8n/reports`, `/hooks/n8n/events/analyze`, `/hooks/n8n/approvals`, `/hooks/n8n/documents/{id}/status`, `/hooks/n8n/notifications` |
| Realtime | `WS /ws?token=…` |

## 7. Security

* Argon2 password hashing; short-lived JWT access tokens (15 min) + rotating refresh tokens
  stored hashed in `sessions` and delivered as an `HttpOnly; SameSite=Strict` cookie.
* RBAC: `viewer` < `operator` < `manager` < `admin`. Approvals need `manager`+ (or the
  role on the rule); integrations, users and rules need `admin`.
* Integration secrets are Fernet-encrypted (`NEXUS_ENCRYPTION_KEY`) and never returned
  to the client (only `has_secret` flags).
* Redis fixed-window rate limiting (global per IP, stricter on auth and hooks).
* Upload validation by magic bytes + size limit; files stored outside the web root with
  random names.
* Structured JSON logs with a redaction filter for secrets/tokens.
* Audit log for logins, configuration changes, approvals, workflow triggers and agent
  tool executions.

## 8. Environment variables

See `.env.example` for the authoritative list: database/redis URLs, `NEXUS_SECRET_KEY`
(JWT), `NEXUS_ENCRYPTION_KEY` (Fernet), `NEXUS_WEBHOOK_SECRET`, LLM provider defaults
(`LLM_PROVIDER`, `OPENAI_API_KEY`, `OPENAI_BASE_URL`, `LLM_DEFAULT_MODEL`,
`EMBEDDING_MODEL`), n8n (`N8N_BASE_URL`, `N8N_API_KEY`, `N8N_WEBHOOK_BASE_URL`), SMTP
defaults, upload limits, CORS origins and rate limits. Values configured in the
Integrations screen override environment defaults.
