<<<<<<< HEAD
﻿# Enterprise IT Incident Intelligence & Resolution Copilot

A local IT support application for investigating VPN disconnects. It gives a support operator one place to collect the user's report, check logs and policies, recommend a fix, confirm recovery, and keep a record of what happened.
=======
---
title: Enterprise IT Copilot
emoji: 🛠️
colorFrom: blue
colorTo: indigo
sdk: docker
app_port: 7860
pinned: false
---

# Enterprise IT Incident Intelligence & Resolution Copilot

A React and FastAPI workbench for VPN incident investigation. It includes incident and ticket management, persistent conversations, document and historical incident retrieval, log analysis, approval and recovery tracking, evidence traceability, and downloadable PDF reports.

It runs locally with zero setup (SQLite + embedded Qdrant) and deploys to free cloud tiers: Vercel (frontend), Render (API), TiDB Cloud (database), Qdrant Cloud (vectors), Upstash (optional cache) and Gemini (LLM + embeddings). See [RENDER_VERCEL_DEPLOYMENT.md](RENDER_VERCEL_DEPLOYMENT.md).
>>>>>>> 8abbb4f (Migrate infrastructure and prepare cloud deployment)

## How the project works

An **incident** records the technical problem, the affected device, and the investigation evidence. A **ticket** tracks who should act, how urgently they should act, and whether the work is still open. The two records can be linked so the operator can move between technical findings and the support queue.

Suppose someone reports that their VPN drops a few minutes after connecting:

1. **Capture the report.** The operator describes the issue in the AI Assistant or creates a ticket. The backend saves the record and any attached logs. A new ticket can be assessed in the background while the operator continues using the app.
2. **Gather relevant evidence.** The investigation looks at the report, device information, and logs associated with the incident. It uses retrieval-augmented generation (RAG) to find useful passages from the Knowledge Base. Sentence Transformers represents the question and document passages as vectors. FAISS finds similar passages, and ranking and deduplication narrow the results before the model receives them.
3. **Compare possible causes.** The Investigation and Resolution Agent chooses checks for the available evidence. For example, it can compare the recorded VPN client version with a supported baseline and check the uploaded logs for link-loss events. The results can support an outdated client, an unstable network, both, or neither. When the evidence is thin, the Assistant can ask for more information.
4. **Recommend and verify.** Based on those results, the Assistant might suggest testing the connection on a wired network. The operator carries out the action and can upload new logs for a recovery check or record what they observed. If the connection still drops, the operator can supply new evidence, ask for another option, or escalate the ticket.
5. **Save the outcome.** SQLite stores the investigation, diagnostic results, and recovery outcome. Once the operator supplies the closure details, the application validates and updates the linked records. The Dashboard reflects their saved status, and the incident PDF summarizes the outcome.

The **IT Support Agent** answers questions such as “How do I configure my VPN?” using relevant knowledge passages. The **Investigation and Resolution Agent** handles technical diagnosis and recommendations. The **Ticket Management Agent** helps assess new tickets and suggest priority or routing. Explicit commands such as assigning or closing a ticket go through backend validation and can run without a model call.

## What you can do

| Page | What to try |
| --- | --- |
| Dashboard | See current issues, ticket priorities, resolution trends, and activity calculated from saved records. Open the underlying records from the dashboard. |
| AI Assistant | Ask a support question, report a problem, attach logs, or give a ticket command. Follow the investigation lifecycle at the bottom of the conversation. |
| Incidents | Review affected assets, open investigation history, attach evidence, and download an incident PDF. |
| Tickets | Create, assign, reprioritize, or reanalyze a ticket. Open its linked investigation and respond to outstanding questions. |
| Knowledge Base | Upload and search PDF, DOCX, Markdown, and UTF-8 text documents. |
| Settings | Select an AI provider and model, test connectivity, manage retrieval settings, or clear demo records. |

## Run locally on Windows

Install Python 3.12 through [uv](https://docs.astral.sh/uv/) and use Node.js 22.12+ or 24. Run these commands from the repository root.

```powershell
uv python install 3.12
uv venv --python 3.12 .venv
<<<<<<< HEAD
uv pip install --python .venv/Scripts/python.exe --index https://download.pytorch.org/whl/cpu --index-strategy unsafe-best-match -r requirements.txt
if (-not (Test-Path backend/.env)) { Copy-Item backend/.env.example backend/.env }
=======
uv pip install --python .venv/Scripts/python.exe -r requirements.txt -r requirements-dev.txt
Copy-Item .env.example .env      # then put your GEMINI_API_KEY in .env
>>>>>>> 8abbb4f (Migrate infrastructure and prepare cloud deployment)
.\.venv\Scripts\python.exe -m uvicorn backend.api:app --host 127.0.0.1 --port 8000
```

Start the frontend in a second terminal from the repository root.

```powershell
npm.cmd --prefix frontend ci
npm.cmd --prefix frontend run dev -- --port 5173
```

Open the [workbench](http://127.0.0.1:5173) or the [interactive API documentation](http://127.0.0.1:8000/docs). Vite forwards frontend API requests to FastAPI. To type-check and build the frontend, run `npm.cmd --prefix frontend run build`.

### Configure an AI provider

<<<<<<< HEAD
Edit your local `backend/.env`. Both committed examples contain blank credentials. Choose a chat model ID available to your provider account.

| Provider | `COPILOT_PROVIDER` | Required variables |
| --- | --- | --- |
| OpenRouter | `openrouter` | `OPENROUTER_API_KEY`, `OPENROUTER_MODEL` |
| Gemini | `gemini` | `GEMINI_API_KEY`, `GEMINI_MODEL` |
| Groq | `groq` | `GROQ_API_KEY`, `GROQ_MODEL` |
=======
Set `COPILOT_PROVIDER` to `gemini` or `groq` in `.env` (project root), then set the matching `GEMINI_API_KEY` / `GEMINI_MODEL` or `GROQ_API_KEY` / `GROQ_MODEL`. Use a chat model ID available to your account. If Settings already has a provider saved, update it there and use **Test connection**. Keys entered in Settings stay on the backend until restart. The backend reads `.env` at the project root first and uses `backend/.env` for values still unset. Restart the backend after editing either file. AI execution requires a working model and key. Offline incident, retrieval, log and ticket features remain available.

### Storage, vectors and embeddings

| Concern | Local default (nothing to configure) | Cloud (set in `.env` / Render) |
| --- | --- | --- |
| Database | SQLite at `runtime/workbench.sqlite3` | `DATABASE_URL=mysql+pymysql://…` (TiDB Cloud Starter or MySQL 8) |
| Vectors | Embedded Qdrant at `runtime/qdrant-local` | `QDRANT_URL` + `QDRANT_API_KEY` (Qdrant Cloud) |
| Embeddings | Gemini `gemini-embedding-001`, 768 dimensions, reusing `GEMINI_API_KEY` | same, or `EMBEDDING_PROVIDER=openai` with any OpenAI-compatible API |
| Cache | in-process | `UPSTASH_REDIS_REST_URL` + `UPSTASH_REDIS_REST_TOKEN` |

Semantic search needs an embedding key. Without one, the app still runs: search endpoints return a clear 503 and investigations continue with device and log evidence. For fully offline embeddings install `requirements-local.txt` (torch + sentence-transformers, about 700 MB) and set `EMBEDDING_PROVIDER=local`. Changing the embedding model or dimensions requires `python -m backend.manage reindex --recreate`; the app refuses to mix vectors from different models.

`.env.example` documents every variable. Management commands:

```powershell
.\.venv\Scripts\python.exe -m backend.manage check --probe        # database, vector store, embeddings, cache
.\.venv\Scripts\python.exe -m backend.manage init-db              # create missing tables (never drops anything)
.\.venv\Scripts\python.exe -m backend.manage migrate-sqlite --source runtime/workbench.sqlite3 --dry-run
.\.venv\Scripts\python.exe -m backend.manage reindex              # incremental; --recreate after a model change
```
>>>>>>> 8abbb4f (Migrate infrastructure and prepare cloud deployment)

Restart FastAPI after editing the environment. If Settings already has a saved selection, update it there and click **Test connection**. Existing process environment values take precedence over both dotenv files, and an optional root `.env` takes precedence over `backend/.env`. Keys entered through Settings are kept in backend memory until restart.

The default offline mode supports manual record management, document search, and log handling. AI-generated answers and investigations require provider access. The CPU embedding model may download weights on first use. With cached weights, set `HF_HUB_OFFLINE=1` to keep embedding-model loading offline.

## Walk through a VPN incident

1. Start with a fresh database or select **Run demo** to load labeled synthetic data. **Expired credentials and unstable link** illustrates why an investigation can need to compare multiple plausible causes. See the [dataset guide](datasets/README.md).
2. Open the issue in **AI Assistant**. Answer the requested questions or attach relevant logs in the same conversation so the next step uses the saved context.
3. Review the recommended action and cited evidence. Approve the demo action or record completion of the manual fix. For a real incident, someone performs the fix outside the workbench.
4. Choose **Verify recovery**. For telemetry verification, attach logs collected after the action. If the operator observed recovery without telemetry, record that observation explicitly. If the issue persists, add the latest evidence and request another recommendation or escalate.
5. Track the linked record in **Tickets** and check its status on the **Dashboard**. Download the saved PDF from **Incident Details**.

<<<<<<< HEAD
### Practice operational commands
=======
- `backend/agent_flow.py` defines the intake, retrieval, investigation, diagnostic and resolution agents, structured tasks, bounded Crews, and conditional Flow routes. The action Flow exposes approval-gated recovery and local ticket creation.
- `backend/agent_runtime.py` stores stage progress, evidence references, approvals, outcomes and escalation in the database. Each run holds a lease with a heartbeat; after a restart or crash, runs whose owner disappeared are marked interrupted (never "succeeded") and can be retried from the persisted conversation. Duplicate launches return 409. The SSE route streams this journal.
- `backend/evidence.py` keeps raw evidence separate from AI output: uploaded originals with SHA-256 hashes, provenance for every evidence item an investigation used, and citations linking hypotheses, diagnostics and recommendations back to evidence (flagged AI-generated or tool-observed). `GET /api/investigations/{id}/evidence` returns the trail with integrity checks.
- Backend services cover Qdrant retrieval, historical similarity, asset inventory and log correlation. Agent tools are scoped to the associated incident. Synthetic evaluation labels are outside agent context.
- `frontend/src` contains the seven workbench pages. The Knowledge Base imports PDF, DOCX, Markdown and UTF-8 text.
>>>>>>> 8abbb4f (Migrate infrastructure and prepare cloud deployment)

Use IDs from the current workspace. Commands such as `Assign TKT-0002 to Network Infrastructure` and `Set priority of TKT-0002 to P2` run through validated database operations. This sample illustrates closing two linked records.

```text
Close TKT-0002 and INC-0002. Root cause: outdated VPN client; Corrective action: upgraded the client; Recovery: confirmed stable access after reconnecting.
```

If the cause, action, or recovery confirmation is missing, the Assistant asks for it in the same conversation. Check the saved ticket and incident status to verify closure. An operator recovery observation without a closure command is recorded separately.

<<<<<<< HEAD
### Try your own data

A fresh database starts empty. Demo fixtures remain in the repository for study and load into SQLite only when requested. **Settings → Clear demo data** removes demo records. The supplied evaluation answers remain separate from evidence passed to the agents.
=======
## Tests

```powershell
.\.venv\Scripts\python.exe -m pytest tests -q                       # mock services only: no keys, no network
$env:TEST_DATABASE_URL="mysql+pymysql://user:pass@host:4000/empty_test_db"; .\.venv\Scripts\python.exe -m pytest tests -q   # whole suite on MySQL/TiDB
$env:RUN_CLOUD_TESTS="1"; .\.venv\Scripts\python.exe -m pytest tests\test_cloud_integration.py -v -rs   # real Gemini/TiDB/Qdrant/Upstash
```

The default suite uses a fake embedding provider, in-memory Qdrant and a fake LLM (real CrewAI agents, Flow and routing). `tests/test_cloud_integration.py` is never mocked; each test skips with a reason when its credential is missing. Point `TEST_DATABASE_URL` only at an empty database created for testing.

## Limitations

The workbench is designed for a single backend process (one uvicorn worker). Cancellation takes effect between bounded provider calls. Diagnostic tools read saved assets and telemetry. Recovery checks and local ticketing do not access enterprise systems. Gemini or Groq receives the incident context, supplied notes and selected evidence when AI execution is enabled. Image-only PDFs require OCR before import.
>>>>>>> 8abbb4f (Migrate infrastructure and prepare cloud deployment)

CSV and JSON-array logs use `timestamp`, `asset_id`, `level`, `event`, and `message`, with optional `code` and `connection`. TXT and LOG accept pipe-delimited records in the order below. Use ISO 8601 timestamps with a timezone offset and a connection state of `connected`, `disconnected`, or `unknown`.

```text
2026-10-05T09:20:00Z | DEVICE-001 | WARN | CLIENT_UNSUPPORTED | CLIENT_UNSUPPORTED | unknown | Client is below the supported baseline
```

Knowledge ingestion extracts text, stores document sections, and indexes embeddings in the background. Default document limits are 30 MB, 750 PDF pages, and two million extracted characters. Configure them with `KNOWLEDGE_UPLOAD_MB`, `KNOWLEDGE_MAX_PAGES`, and `KNOWLEDGE_MAX_CHARS`. Image-only PDFs require OCR before import.

## Study the architecture

Three request paths illustrate where model reasoning, retrieval, and deterministic code fit.

```mermaid
flowchart LR
    UI[React workbench] --> API[FastAPI]
    API --> Route[Intent routing]
    Route -->|Support question| RAG[Retrieve and rank knowledge]
    RAG --> Support[IT Support Agent]
    Route -->|Investigation| Flow[CrewAI Flow]
    Flow --> Checks[Run evidence checks]
    Checks --> Result[Compare causes and recommend an action]
    Route -->|Explicit record update| Ops[Validate and persist operation]
    API -->|New ticket| Queue[Persistent ticket queue]
    Queue --> Triage[Ticket Management Agent]
    Triage -->|Technical investigation needed| Flow
    Ops --> DB[(SQLite)]
    Queue --> DB
    Result --> DB
```

| Concept | Read the code | What to follow |
| --- | --- | --- |
| Intent routing | [agent_api.py](backend/agent_api.py), [support.py](backend/support.py) | How a question, investigation, or explicit record update takes a different path. |
| Retrieval-augmented generation | [retrieval.py](backend/retrieval.py), [workflow.py](backend/workflow.py) | How Sentence Transformers and FAISS find candidate passages, then reranking and deduplication narrow what reaches the model. |
| Agent roles and tool execution | [crew_tasks.py](backend/crew_tasks.py), [agent_flow.py](backend/agent_flow.py), [agent_telemetry.py](backend/agent_telemetry.py) | How the Investigation and Resolution Agent plans checks and uses their recorded results to compare candidate causes. |
| Durable job processing | [ticket_jobs.py](backend/ticket_jobs.py), [agent_runtime.py](backend/agent_runtime.py) | How ticket analysis is queued, resumed, and reflected in the investigation timeline. |
| Operational writes | [operations.py](backend/operations.py), [db.py](backend/db.py) | How requests validate record IDs, transitions, and closure facts before committing changes. |
| UI and reporting | [frontend/src](frontend/src), [dashboard.py](backend/dashboard.py), [report.py](backend/report.py) | How dashboard aggregates, persisted lifecycle updates, and PyMuPDF reports reach the operator. |

Compare a support question with a closure command. The support answer depends on retrieved context and model output. Closure depends on confirmed operator facts and validated SQLite writes. Compare both with a technical investigation, where executing a diagnostic, recommending a fix, and verifying recovery are separate events.

SQLite defaults to `runtime/workbench.sqlite3`. FAISS indexes live under `runtime/vector-index`. The [CrewAI implementation guide](CREWAI_IMPLEMENTATION.md) explains the three agent roles, conditional routing, provider fallback, and timing logs. The [final implementation report](FINAL_IMPLEMENTATION_REPORT.md) records the smoke checks and remaining verification gaps.

## Local use and repository hygiene

The workbench runs as a single local backend process. Diagnostics use stored assets and uploaded telemetry. Ticketing and recovery checks operate within the workbench. AI calls send incident context, user notes, and selected evidence to the configured provider, so use synthetic examples or approved data.

Commit source code, pinned dependency files, documentation, and `.env.example` templates. Git ignores local `.env` files, SQLite databases, vector indexes, Python environments, and frontend build output. Before committing, use `git status --short` and `git diff --cached --stat` to review what is included.
