# Enterprise IT Copilot — Complete Project Overview

## 1. What the project is

Enterprise IT Copilot is an AI assistant that helps IT support staff investigate VPN incidents. Examples are "VPN disconnects right after connecting" and "the tunnel drops when the laptop is idle at lunch".

A support operator describes a problem or runs a demo scenario. The Copilot then:

1. collects the evidence that belongs to the incident (VPN logs, knowledge-base documents, similar past incidents),
2. uses AI agents to list possible causes and pick diagnostic checks,
3. runs read-only checks on the stored evidence,
4. recommends one fix, with a reason and citations to the evidence,
5. waits for a human to approve it (human-in-the-loop),
6. verifies recovery from telemetry and marks the incident Resolved, or escalates it to a support ticket.

Every claim the AI makes must point to a real evidence ID. Citations that do not exist are replaced with `[unverified citation]`. Every piece of evidence stores a SHA-256 hash, so later tampering can be detected.

**Live deployment**
- Frontend: https://enterprisecopilot.vercel.app (Vercel, deployed with the Vercel CLI from `frontend/`)
- Backend API: Render (Python web service, Singapore region)
- Database: TiDB Cloud Starter (MySQL-compatible)
- Vector database: Qdrant Cloud, collection `enterprise-copilot`
- LLM and embeddings: Google Gemini

---

## 2. Architecture

```
 Browser (React + Vite app on Vercel)
      │  HTTPS: JSON REST calls + Server-Sent Events (live progress)
      │  Auth: password → signed Bearer token (12 h); 60-second "ticket" for streams and downloads
      ▼
 FastAPI backend (Render, 1 worker, uvicorn)
      │
      ├── Auth gate, CORS, operator-origin check        (auth.py, agent_api.py)
      ├── REST API: incidents, tickets, logs, docs ...  (api.py)
      ├── Agent runtime: DB-backed queue + thread pool  (agent_runtime.py)
      │       └── CrewAI Flow with 6 agents             (agent_flow.py, crew_tasks.py)
      │              ├── Gemini LLM                     (provider.py)
      │              ├── Diagnostic tools (read-only)   (agent_telemetry.py, diagnostics.py)
      │              └── Retrieval (RAG)                (retrieval.py, support.py)
      ├── Evidence trail (SHA-256, provenance, citations) (evidence.py)
      ├── PDF report                                     (report.py)
      └── Logging + Sentry (optional)                    (observability.py)
      │
      ├──► TiDB Cloud (MySQL protocol, TLS)   all relational data (30 tables)
      ├──► Qdrant Cloud                       768-dim vectors of knowledge chunks and past incidents
      ├──► Gemini API                         chat model + gemini-embedding-001
      └──► Upstash Redis (optional)           cache only; the app works without it
```

---

## 3. Technology stack: what is used where

### Frontend (`frontend/`)
| Technology | Where / why |
|---|---|
| **React 19** | The whole UI. Pages are in `frontend/src/pages/`. |
| **TypeScript 5.9** | Type safety. Shared types are in `types.ts`. |
| **Vite 7** | Dev server and production build (`npm run build` → `dist/`). |
| **react-markdown** | Renders the Copilot's Markdown answers (bold text, lists, source links). |
| **EventSource (SSE)** | Live progress of an investigation ("Investigating the issue" → "Preparing a solution"). |
| **Polling fallback** | Every 4 s while a run is busy, in case the live stream is blocked by a proxy. |
| **Hash routing** | `#dashboard`, `#copilot/...` and so on (`main.tsx`). Needs no server rewrites. |
| **Vercel** | Hosting. `frontend/vercel.json` holds the config. `VITE_API_URL` points to Render. |

**Pages**

| Page | What it does |
|---|---|
| Dashboard | Counts, open incidents, drill-downs. |
| AI Assistant (Copilot.tsx) | Conversations, live progress, recommendation, Approve/Reject/Verify, follow-up questions. |
| Incidents | Incident detail, evidence, PDF download. |
| Knowledge Base | Upload, search and reindex documents. |
| Tickets | Escalated support tickets. |
| Logs | Uploaded VPN log files and parsed events. |
| Settings | Model and provider, retrieval settings (chunk size 900, overlap 120, top_k 5), connection test. |

`api.ts` is the one place that talks to the backend. It adds the Bearer token, and for streams and downloads it asks for a 60-second ticket (`ticketUrl`, `openProtected`).

### Backend (`backend/`)
| Technology | Where / why |
|---|---|
| **Python 3.12** | Runtime (`.python-version`). |
| **FastAPI** | REST API (`api.py`, `agent_api.py`, `auth.py`). Pydantic validates every request. |
| **Uvicorn** | ASGI server. One worker, because the run supervisor and live counters live in one process. |
| **CrewAI 1.15** | Agent orchestration. A `Flow` routes between investigate / question / alternative modes (`agent_flow.py`). `reason()` in `crew_tasks.py` runs one Agent + Task + Crew and returns validated JSON. |
| **Pydantic 2** | Structured LLM output schemas (`InvestigationPlan`, `EvaluatedResolution`, `FollowUp`). If the output is invalid it is repaired once; a second failure is reported visibly. |
| **SQLAlchemy 2 + PyMySQL** | ORM and driver for TiDB (and SQLite locally) in `db.py`. |
| **certifi** | CA bundle for TLS to TiDB. |
| **qdrant-client** | Vector search (`vector_store.py`). Cloud in production, embedded on-disk Qdrant locally. |
| **httpx** | Calls to the Gemini and Upstash REST APIs. |
| **PyMuPDF / python-docx** | Extract text from uploaded PDF and DOCX documents (`retrieval.py`). |
| **python-multipart** | File uploads (logs, documents). |
| **sentry-sdk** | Optional error tracking. Secrets are redacted (`observability.py`). |
| **python-dotenv** | Loads `backend/.env` locally. |

### AI
| Component | Used for |
|---|---|
| **Gemini `gemini-3.5-flash-lite`** | All reasoning: investigation plan, resolution, follow-up answers (`provider.py`). |
| **Gemini `gemini-embedding-001` (768 dims)** | Embeds document chunks, past incidents and queries (`embeddings.py`). Vectors are L2-normalised and their dimension is checked. |
| **RAG** | A question → embedding → Qdrant top-k search → passages put into the prompt with citation IDs (`DOC-0005 · Runbook · chunk 5`). |

### Data and infrastructure
| Service | Stores |
|---|---|
| **TiDB Cloud** | 30 tables: incidents, conversations, messages, investigations, hypotheses, diagnostics, resolutions, evidence, evidence_artifacts / provenance / citations, documents, document_chunks, log_files, log_events, historical_incidents, tickets, ticket_jobs, agent_runs, agent_stages, agent_executions, agent_run_leases, agent_escalations, settings, activity, assets, app_locks, vector_index_state, log_upload_digests. |
| **Qdrant Cloud** | Vectors plus payload for knowledge chunks and historical incidents. |
| **Render** | Backend hosting (`render.yaml` Blueprint: build, start, health check `/api/health`, environment variables). |
| **Vercel** | Frontend hosting. |
| **Upstash Redis** | Optional cache for embeddings and search results. Never stores records that exist only in the cache. |

### Testing and tooling
- **pytest**: 94 tests passing, plus 4 opt-in tests against real cloud services (`RUN_CLOUD_TESTS=1`).
- A **FakeLLM** in `tests/test_agents.py` replaces Gemini, so agent tests are deterministic and free.
- `python -m backend.manage`: `init-db`, `check --probe`, `migrate-sqlite`, `reindex`, `embedding-probe`.

---

## 4. The six agents (`agent_runtime.py: AGENTS`)

| Agent | Role |
|---|---|
| Incident Intake Agent | Reads a newly reported issue and extracts its details (asset, symptom, time). |
| Knowledge Retrieval Agent | Collects incident evidence, documents and similar past incidents. |
| Investigation Agent | Generates hypotheses (possible causes) and candidate actions, and chooses up to 4 checks. |
| Diagnostic Agent | Runs the chosen read-only checks on stored evidence. |
| Resolution Agent | Compares solutions, rejects unsupported causes, and recommends one action, asks for logs, or escalates. |
| IT Support Agent | Answers follow-up questions in a conversation, using RAG. |

**Diagnostic checks (tools):**
- check_vpn_client_version
- check_network_stability
- check_dns_resolution
- check_authentication_status
- check_vpn_configuration
- check_session_timeout
- check_gateway_availability
- check_connection_status
- check_recorded_firewall_events

All of them only analyse stored evidence. They never touch real infrastructure.

---

## 5. How it works, step by step

### A. Investigation (`mode = "investigate"`)
1. **Launch**: the operator clicks *Run demo* or *New conversation*, which calls `POST /api/copilot/launch`. The incident, conversation and run are created. The run is queued in the `agent_runs` table and a thread-pool worker picks it up.
2. **Stage "Checking available information"**: `workflow.collect()` gathers log events, KB passages (Qdrant search) and similar historical incidents. Each one is saved as an `Evidence` row with a SHA-256 hash and provenance.
3. **Stage "Investigating the issue"** (first LLM call): CrewAI `reason()` sends the schema and the context to Gemini, which returns an `InvestigationPlan` (hypotheses, checks, candidate actions, clarification, intake). If an essential detail is missing, the run pauses with the state `needs_details` and asks the operator.
4. **Stage "Checking the evidence"**: the chosen checks run in parallel (up to 4 threads) and each result is saved in `diagnostics`.
5. **Stage "Preparing a solution"** (second LLM call): the agent returns an `EvaluatedResolution`. Its `disposition` is one of:
   - `recommend`: the state becomes `awaiting_approval` and the incident becomes "Awaiting Confirmation";
   - `request_logs`: the agent asks for more logs;
   - `escalate`: the `create_support_ticket` tool creates a ticket.
6. Supporting evidence IDs are validated against the database. Only real IDs are kept, and citations are recorded.

### B. Human approval (human-in-the-loop)
Commands are sent with `POST /api/conversations/{id}/commands`:

| Command | Effect |
|---|---|
| `approve` | Records a simulated action (only on demo incidents). |
| `manual_complete` | The operator did the fix by hand. |
| `reject` | Rejects the recommendation. `alternative` then asks for a different fix that does not repeat the rejected one. |
| `verify` | Runs the `verify_connection_recovery` tool. Recovery passes only if, after the fix, the telemetry shows TUNNEL_UP, then ACCESS_OK, and at least 5 minutes of stability with no errors. On pass the state becomes `resolved`; otherwise the result is `fail` or `inconclusive`. |
| `confirm_recovery` | The user confirms recovery and describes how. |
| `escalate` | Creates a support ticket. |
| `retry` | Runs the operation again. |
| `cancel` | Stops the run. |

### C. Follow-up question (`mode = "question"`)
1. The IT Support Agent searches the KB for the question (RAG).
2. It builds context from the last messages, the summary, the recommendation, the verification result and the diagnostics.
3. Gemini returns `FollowUp` JSON. Any cited ID that is not in the sources becomes `[unverified citation]`, and real document sources are appended as links.

### D. Live updates
- The worker writes stage rows, and `live.py` bumps an in-process counter.
- `GET /api/conversations/{id}/events?ticket=...` (SSE) sends new state only when the counter moves.
- If the stream is blocked, the frontend polls every 4 seconds.

### E. Reliability rules
- Run leases with heartbeats. If the server restarts, a running job is marked **interrupted**, never "succeeded", and can be retried.
- The LLM call has a deadline (80 s) and can be cancelled.
- Invalid AI output is repaired once. If it fails again, the run fails with a visible error and no default values are fabricated.
- `MAX_CONCURRENT_INVESTIGATIONS=1` on Render Free (0.1 CPU, 512 MB).

---

## 6. Security

| Area | How it is handled |
|---|---|
| Password gate | Enabled when `APP_PASSWORD` is set. The login returns an HMAC-signed Bearer token (`v1.exp.sig`, 12 hours). |
| Tickets | EventSource and download links cannot send headers. They use a **60-second, path-scoped ticket** (`t1.exp.sig`), so the long-lived token never appears in a URL or a log. A ticket only works for its own path: the events stream, the report, an artifact download or a document. |
| CORS | Only the configured `CORS_ORIGINS` (the Vercel URL) may call the API. |
| Operator commands | The `Origin` header must be localhost or a configured frontend origin. The `Host` header is never trusted, which blocks DNS-rebinding attacks. |
| Secrets | Kept only in Render and Vercel environment variables, never in Git (`.env` is in `.gitignore`). Logs redact keys. |
| TLS to TiDB | Uses the certifi CA bundle. |
| Evidence integrity | Original uploads are stored with SHA-256 hashes. `/api/evidence/{id}/verify` re-hashes them to detect tampering. |
| Safe actions | Remediation is simulated, and only on synthetic demo incidents. The tools are read-only. |

---

## 7. Folder map

```
enterprise_copilot/
├── backend/            FastAPI app, agents, database, retrieval
│   ├── api.py               main REST routes + app startup
│   ├── agent_api.py         launch / commands / SSE events / report
│   ├── agent_runtime.py     queue, worker, stages, state transitions, AGENTS
│   ├── agent_flow.py        CrewAI Flow (investigate / question / alternative / verify)
│   ├── crew_tasks.py        reason(): Agent+Task+Crew → validated JSON, one repair retry
│   ├── agent_schemas.py     Pydantic output schemas
│   ├── agent_telemetry.py   the 9 diagnostic checks
│   ├── diagnostics.py       recovery verification logic
│   ├── provider.py          Gemini transport, deadlines, metrics
│   ├── retrieval.py         chunking, embedding, Qdrant search, citations
│   ├── embeddings.py        embedding providers + dimension checks
│   ├── vector_store.py      Qdrant client (cloud / local)
│   ├── db.py, agent_db.py   SQLAlchemy models, TiDB/SQLite engine
│   ├── evidence.py          SHA-256 artifacts, provenance, citations
│   ├── auth.py              password, tokens, tickets
│   ├── support.py           intent detection + follow-up answers
│   ├── workflow.py          evidence collection for an incident
│   ├── report.py            PDF report
│   ├── ticket_jobs.py       persistent ticket queue with priority aging
│   ├── live.py              change counter for SSE
│   ├── cache.py             optional Upstash Redis
│   ├── observability.py     JSON logs, redaction, Sentry
│   └── manage.py            CLI: init-db, check, migrate, reindex
├── frontend/           React + Vite + TypeScript app
├── tests/              pytest suite (94 tests)
├── datasets/           demo scenarios, evidence, evaluation data
├── render.yaml         Render Blueprint
└── requirements*.txt   Python dependencies (no torch/faiss: embeddings via API)
```

---

## 8. Demo script (5 minutes)

1. Open the Vercel URL and sign in with the app password.
2. Dashboard: show the incidents and their statuses.
3. AI Assistant → **Run demo** → pick "Drop after lunch". Watch the stages run.
4. Show the **Resolution and recovery** card: the likely issue (IDLE_LIMIT after 1800 s), the steps, the expected outcome, and citations such as `LOG-9/221 DOC-0005 HIST-0017`.
5. Click **Approve** ("Action recorded · Approved simulation"), then **Verify recovery**. The result is Recovery · pass, and the incident becomes **Resolved**.
6. Ask a follow-up: "Why did the session drop?". The answer cites DOC-0005.
7. Open Tickets or Incidents and download the PDF report.
8. Optional: Knowledge Base → search "idle timeout" to show RAG.

---

## 9. Known limits (be honest about these)

- Remediation is **simulated**. The system never changes real VPN servers.
- Render Free sleeps when idle, so the first request after a while is slow (cold start).
- Only one investigation runs at a time on the free tier.
- Memory use on Linux at 512 MB has not been measured. The only measurement is about 246 MB on Windows, taken with older code.
- Live SSE can be buffered by proxies, which is why the 4-second polling fallback exists.
- The domain is limited to VPN incidents.
