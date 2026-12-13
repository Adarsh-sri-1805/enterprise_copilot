# Enterprise Copilot

Enterprise Copilot is an AI-assisted IT support workbench for managing incidents, tickets, technical investigations, evidence, and knowledge-base search. It combines a React + Vite frontend with a FastAPI backend and CrewAI-based agent workflows.

## Live deployment

| Part | Where it runs | URL |
| --- | --- | --- |
| Frontend | Vercel | https://enterprisecopilot.vercel.app |
| Backend API | Render (Free, one Uvicorn worker) | https://enterprise-copilot-avjf.onrender.com |
| Database | TiDB Cloud (MySQL-compatible) | — |
| Vectors | Qdrant Cloud, collection `enterprise-copilot` | — |
| LLM / embeddings | Gemini `gemini-3.5-flash-lite` / `gemini-embedding-001` (768 dims) | — |

The site is password-protected. The first request after the backend has been idle can take up to a minute while Render wakes it up. The sidebar shows **Hosted workspace · `<build id>`**, so you can tell which frontend build is live.

More documents:
- [PROJECT_OVERVIEW_FULL.md](PROJECT_OVERVIEW_FULL.md): full architecture and stack
- [VIVA_PREPARATION.md](VIVA_PREPARATION.md): Q&A for the viva
- [RENDER_VERCEL_DEPLOYMENT.md](RENDER_VERCEL_DEPLOYMENT.md): step-by-step deployment

## How the project works

An **incident** records the technical problem, the affected device, and the investigation evidence. A **ticket** tracks who should act, how urgently they should act, and whether the work is still open. The two records can be linked so the operator can move between technical findings and the support queue.

Suppose someone reports that their VPN drops a few minutes after connecting:

1. **Capture the report.** The operator describes the issue in the AI Assistant or creates a ticket. The backend saves the record and any attached logs. A new ticket can be assessed in the background while the operator continues using the app.
2. **Gather relevant evidence.** The investigation looks at the report, device information, and logs associated with the incident. It uses retrieval-augmented generation (RAG) to find useful passages from the Knowledge Base. In the cloud configuration, Gemini creates embeddings and Qdrant stores and searches vectors. The local configuration can use the embedded Qdrant store.
3. **Compare possible causes.** The Investigation and Resolution Agent chooses checks for the available evidence. For example, it can compare the recorded VPN client version with a supported baseline and check the uploaded logs for link-loss events. The results can support an outdated client, an unstable network, both, or neither. When the evidence is thin, the Assistant can ask for more information.
4. **Recommend and verify.** Based on those results, the Assistant might suggest testing the connection on a wired network. The operator carries out the action and can upload new logs for a recovery check or record what they observed. If the connection still drops, the operator can supply new evidence, ask for another option, or escalate the ticket.
5. **Save the outcome.** The configured relational database stores the investigation, diagnostic results, and recovery outcome. Once the operator supplies the closure details, the application validates and updates the linked records. The Dashboard reflects their saved status, and the incident PDF summarizes the outcome.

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
uv pip install --python .venv/Scripts/python.exe -r requirements.txt -r requirements-dev.txt

if (-not (Test-Path .env)) {
    Copy-Item .env.example .env
}
if (-not (Test-Path backend/.env)) {
    Copy-Item backend/.env.example backend/.env
}

.\.venv\Scripts\python.exe -m uvicorn backend.api:app --host 127.0.0.1 --port 8000
```

Start the frontend in a second terminal from the repository root.

```powershell
npm.cmd --prefix frontend ci
npm.cmd --prefix frontend run dev -- --port 5173
```

Open the [workbench](http://127.0.0.1:5173) or the [interactive API documentation](http://127.0.0.1:8000/docs). Vite forwards frontend API requests to FastAPI. To type-check and build the frontend, run:

```powershell
npm.cmd --prefix frontend run build
```

## Configure an AI provider

Set `COPILOT_PROVIDER` to `offline`, `gemini`, `groq`, or `openrouter` in your environment file. Choose a chat model ID available to your provider account.

| Provider | `COPILOT_PROVIDER` | Required variables |
| --- | --- | --- |
| Offline | `offline` | No provider key |
| Gemini | `gemini` | `GEMINI_API_KEY`, `GEMINI_MODEL` |
| Groq | `groq` | `GROQ_API_KEY`, `GROQ_MODEL` |
| OpenRouter | `openrouter` | `OPENROUTER_API_KEY`, `OPENROUTER_MODEL` |

The backend reads environment variables already present in the process first. It then loads the project-root `.env`, with `backend/.env` providing values that are still unset. Restart FastAPI after editing environment files. If Settings already has a provider saved, update it there and click **Test connection**. Keys entered through Settings are held in backend memory until restart; use environment variables for persistent configuration.

AI-generated answers and investigations require a working provider and key. Offline incident, retrieval, log, and ticket operations remain available where their required local services are configured.

## Storage, vectors, and embeddings

The application supports local development defaults and cloud services. Configure cloud credentials in the deployment environment rather than committing secrets.

| Concern | Local default | Cloud configuration |
| --- | --- | --- |
| Relational database | SQLite at `runtime/workbench.sqlite3` | `DATABASE_URL` using the MySQL protocol for TiDB Cloud Starter or MySQL 8 |
| Vector store | Embedded Qdrant at `runtime/qdrant-local` | `QDRANT_URL` and `QDRANT_API_KEY` for Qdrant Cloud |
| Embeddings | Configured embedding provider | Gemini `gemini-embedding-001` with the configured embedding dimensions |
| Cache | In-process cache | Optional Upstash Redis using `UPSTASH_REDIS_REST_URL` and `UPSTASH_REDIS_REST_TOKEN` |

For TiDB Cloud, use the connection details supplied by the TiDB console. The application expects a MySQL-compatible connection URL; do not substitute a PostgreSQL URL. Keep the provider's required TLS settings enabled.

Semantic search requires a working embedding provider and credentials. Without them, search may report that the embedding service is unavailable while non-semantic incident and ticket functionality remains available. For fully offline embeddings, install `requirements-local.txt` (torch + sentence-transformers, approximately 700 MB) and set `EMBEDDING_PROVIDER=local`.

Changing the embedding model or vector dimensions requires a full reindex:

```powershell
.\.venv\Scripts\python.exe -m backend.manage reindex --recreate
```

Do not change embedding dimensions on an existing collection without planning and performing the corresponding reindex. The application checks embedding signatures to avoid mixing vectors generated by different models.

`.env.example` and `backend/.env.example` document configuration variables. Useful management commands:

```powershell
.\.venv\Scripts\python.exe -m backend.manage check --probe
.\.venv\Scripts\python.exe -m backend.manage init-db
.\.venv\Scripts\python.exe -m backend.manage migrate-sqlite --source runtime/workbench.sqlite3 --dry-run
.\.venv\Scripts\python.exe -m backend.manage reindex
```

`init-db` creates missing tables; it is not a substitute for reviewing a migration or validating a production database. The SQLite migration command is shown in dry-run mode. Review its output and back up data before any real migration. Do not point migration or test commands at a production database unless the operation has been explicitly reviewed.

## Walk through a VPN incident

1. Start with a fresh database or select **Run demo** to load labeled synthetic data. **Expired credentials and unstable link** illustrates why an investigation can need to compare multiple plausible causes. See the [dataset guide](datasets/README.md).
2. Open the issue in **AI Assistant**. Answer the requested questions or attach relevant logs in the same conversation so the next step uses the saved context.
3. Review the recommended action and cited evidence. Approve the demo action or record completion of the manual fix. For a real incident, someone performs the fix outside the workbench.
4. Choose **Verify recovery**. For telemetry verification, attach logs collected after the action. If the operator observed recovery without telemetry, record that observation explicitly. If the issue persists, add the latest evidence and request another recommendation or escalate.
5. Track the linked record in **Tickets** and check its status on the **Dashboard**. Download the saved PDF from **Incident Details**.

## Implementation overview

- `backend/agent_flow.py` defines the intake, retrieval, investigation, diagnostic, and resolution agents, structured tasks, bounded Crews, and conditional Flow routes. The action Flow exposes approval-gated recovery and local ticket creation.
- `backend/agent_runtime.py` stores stage progress, evidence references, approvals, outcomes, and escalation in the database. Each run holds a lease with a heartbeat; after a restart or crash, runs whose owner disappeared are marked interrupted rather than succeeded and can be retried from the persisted conversation. Duplicate launches return a conflict response. The SSE route streams this journal.
- `backend/evidence.py` keeps raw evidence separate from AI output: uploaded originals with SHA-256 hashes, provenance for evidence used by an investigation, and citations linking hypotheses, diagnostics, and recommendations back to evidence. `GET /api/investigations/{id}/evidence` returns the trail with integrity checks.
- Backend services cover vector retrieval, historical similarity, asset inventory, and log correlation. Agent tools are scoped to the associated incident. Synthetic evaluation labels are kept outside agent context.
- `frontend/src` contains the workbench pages. The Knowledge Base imports PDF, DOCX, Markdown, and UTF-8 text.

Use IDs from the current workspace. Commands such as `Assign TKT-0002 to Network Infrastructure` and `Set priority of TKT-0002 to P2` run through validated database operations. This sample illustrates closing two linked records.

```text
Close TKT-0002 and INC-0002. Root cause: outdated VPN client; Corrective action: upgraded the client; Recovery: confirmed stable access after reconnecting.
```

If the cause, action, or recovery confirmation is missing, the Assistant asks for it in the same conversation. Check the saved ticket and incident status to verify closure. An operator recovery observation without a closure command is recorded separately.

## Try your own data

A fresh database starts empty. Demo fixtures remain in the repository for study and load only when requested. **Settings → Clear demo data** removes demo records. The supplied evaluation answers remain separate from evidence passed to the agents.

## Deploy

- **Backend (Render):** `render.yaml` runs `uvicorn backend.api:app --workers 1`, with the health check at `/api/health`. Enter secrets in the Render dashboard. `CORS_ORIGINS` must list every frontend URL, for example `https://enterprisecopilot.vercel.app`.
- **Frontend (Vercel):** set `VITE_API_URL` to the Render URL. Deploy from **inside `frontend/`**:

  ```powershell
  cd frontend
  npx vercel --prod
  ```

  If you run it from the repository root, Vercel finds `backend/api.py`, tries to deploy a FastAPI app, and the build fails.

## Authentication and live updates

- Login uses `APP_PASSWORD` and returns an HMAC-signed bearer token that lasts 12 hours.
- Some requests cannot send an `Authorization` header: live events (EventSource), PDF downloads and document links. For these, the frontend asks `POST /api/auth/ticket` for a ticket that lasts **60 seconds** and works only for **one path**. The long-lived token is never put in a URL, and `?access_token=` is rejected.
- Live progress comes over Server-Sent Events. A stream lasts at most 15 minutes (`SSE_MAX_SECONDS`). When a stream drops, the client opens a new one with a **fresh ticket**. It waits 3 seconds before the first retry and doubles the wait after each failure, up to 30 seconds. While a run is busy, the frontend also polls every 4 seconds, so progress still shows if a proxy blocks the stream.
- State-changing commands such as launch, approve and verify are accepted only from localhost or a configured frontend origin.

## Tests

Run the default automated suite using mock external services:

```powershell
.\.venv\Scripts\python.exe -m pytest tests -q
```

For a MySQL/TiDB integration run, use a dedicated empty test database and the connection string format required by the application:

```powershell
$env:TEST_DATABASE_URL = "mysql+pymysql://<user>:<password>@<host>:4000/<empty_test_db>"
.\.venv\Scripts\python.exe -m pytest tests -q
```

For real cloud integration tests, configure the required credentials and explicitly enable the cloud test suite:

```powershell
$env:RUN_CLOUD_TESTS = "1"
.\.venv\Scripts\python.exe -m pytest tests\test_cloud_integration.py -v -rs
```

The default suite uses a fake embedding provider, in-memory vector storage, and a fake LLM while exercising the application workflows. `tests/test_cloud_integration.py` uses real configured services; tests may skip with a reason when credentials are missing. Point `TEST_DATABASE_URL` only at an empty database created specifically for testing, never at production data.

## Limitations

The workbench is designed for a single backend process (one Uvicorn worker). Cancellation takes effect between bounded provider calls. Diagnostic tools read saved assets and telemetry. Recovery checks and local ticketing do not access enterprise systems. When AI execution is enabled, the configured LLM provider receives the incident context, supplied notes, and selected evidence. Image-only PDFs require OCR before import.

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
    Ops --> DB[(Configured relational database)]
    Queue --> DB
    Result --> DB
    RAG --> VDB[(Qdrant vector store)]
```

| Concept | Read the code | What to follow |
| --- | --- | --- |
| Intent routing | `backend/agent_api.py`, `backend/support.py` | How a question, investigation, or explicit record update takes a different path. |
| Retrieval-augmented generation | `backend/retrieval.py`, `backend/workflow.py` | How configured embeddings and vector search find candidate passages, then ranking and deduplication narrow what reaches the model. |
| Agent roles and tool execution | `backend/crew_tasks.py`, `backend/agent_flow.py`, `backend/agent_telemetry.py` | How the Investigation and Resolution Agent plans checks and uses their recorded results to compare candidate causes. |
| Durable job processing | `backend/ticket_jobs.py`, `backend/agent_runtime.py` | How ticket analysis is queued, resumed, and reflected in the investigation timeline. |
| Operational writes | `backend/operations.py`, `backend/db.py` | How requests validate record IDs, transitions, and closure facts before committing changes. |
| UI and reporting | `frontend/src`, `backend/dashboard.py`, `backend/report.py` | How dashboard aggregates, persisted lifecycle updates, and PDF reports reach the operator. |

Compare a support question with a closure command. The support answer depends on retrieved context and model output. Closure depends on confirmed operator facts and validated database writes. Compare both with a technical investigation, where executing a diagnostic, recommending a fix, and verifying recovery are separate events.

The local relational database defaults to `runtime/workbench.sqlite3`; cloud deployments can use the configured MySQL-compatible database. Local Qdrant data defaults to `runtime/qdrant-local`; cloud deployments can use Qdrant Cloud. The [CrewAI implementation guide](CREWAI_IMPLEMENTATION.md) explains the three agent roles, conditional routing, provider fallback, and timing logs. The [final implementation report](FINAL_IMPLEMENTATION_REPORT.md) records the smoke checks and remaining verification gaps.

## Local use and repository hygiene

The workbench runs as a single backend process. Diagnostics use stored assets and uploaded telemetry. Ticketing and recovery checks operate within the workbench. AI calls send incident context, user notes, and selected evidence to the configured provider, so use synthetic examples or approved data.

Commit source code, pinned dependency files, documentation, and `.env.example` templates. Git ignores local `.env` files, databases, vector indexes, Python environments, and frontend build output. Before committing, use `git status --short` and `git diff --cached --stat` to review what is included.
