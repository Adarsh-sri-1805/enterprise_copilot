# Enterprise IT Incident Intelligence & Resolution Copilot

A local IT operations workbench for investigating VPN disconnects. It combines a React interface, a FastAPI backend, CrewAI workflows, and a SQLite database. Use it to study how an assistant can answer a knowledge question, investigate evidence, recommend a fix, verify recovery, and manage the associated ticket.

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
uv pip install --python .venv/Scripts/python.exe --index https://download.pytorch.org/whl/cpu --index-strategy unsafe-best-match -r requirements.txt
if (-not (Test-Path backend/.env)) { Copy-Item backend/.env.example backend/.env }
.\.venv\Scripts\python.exe -m uvicorn backend.api:app --host 127.0.0.1 --port 8000
```

Start the frontend in a second terminal from the repository root.

```powershell
npm.cmd --prefix frontend ci
npm.cmd --prefix frontend run dev -- --port 5173
```

Open the [workbench](http://127.0.0.1:5173) or the [interactive API documentation](http://127.0.0.1:8000/docs). Vite forwards frontend API requests to FastAPI. To type-check and build the frontend, run `npm.cmd --prefix frontend run build`.

### Configure an AI provider

Edit your local `backend/.env`. Both committed examples contain blank credentials. Choose a chat model ID available to your provider account.

| Provider | `COPILOT_PROVIDER` | Required variables |
| --- | --- | --- |
| OpenRouter | `openrouter` | `OPENROUTER_API_KEY`, `OPENROUTER_MODEL` |
| Gemini | `gemini` | `GEMINI_API_KEY`, `GEMINI_MODEL` |
| Groq | `groq` | `GROQ_API_KEY`, `GROQ_MODEL` |

Restart FastAPI after editing the environment. If Settings already has a saved selection, update it there and click **Test connection**. Existing process environment values take precedence over both dotenv files, and an optional root `.env` takes precedence over `backend/.env`. Keys entered through Settings are kept in backend memory until restart.

The default offline mode supports manual record management, document search, and log handling. AI-generated answers and investigations require provider access. The CPU embedding model may download weights on first use. With cached weights, set `HF_HUB_OFFLINE=1` to keep embedding-model loading offline.

## Walk through a VPN incident

1. Start with a fresh database or select **Run demo** to load labeled synthetic data. **Expired credentials and unstable link** illustrates why an investigation can need to compare multiple plausible causes. See the [dataset guide](datasets/README.md).
2. Open the issue in **AI Assistant**. Answer the requested questions or attach relevant logs in the same conversation so the next step uses the saved context.
3. Review the recommended action and cited evidence. Approve the demo action or record completion of the manual fix. For a real incident, someone performs the fix outside the workbench.
4. Choose **Verify recovery**. For telemetry verification, attach logs collected after the action. If the operator observed recovery without telemetry, record that observation explicitly. If the issue persists, add the latest evidence and request another recommendation or escalate.
5. Track the linked record in **Tickets** and check its status on the **Dashboard**. Download the saved PDF from **Incident Details**.

### Practice operational commands

Use IDs from the current workspace. Commands such as `Assign TKT-0002 to Network Infrastructure` and `Set priority of TKT-0002 to P2` run through validated database operations. This sample illustrates closing two linked records.

```text
Close TKT-0002 and INC-0002. Root cause: outdated VPN client; Corrective action: upgraded the client; Recovery: confirmed stable access after reconnecting.
```

If the cause, action, or recovery confirmation is missing, the Assistant asks for it in the same conversation. Check the saved ticket and incident status to verify closure. An operator recovery observation without a closure command is recorded separately.

### Try your own data

A fresh database starts empty. Demo fixtures remain in the repository for study and load into SQLite only when requested. **Settings → Clear demo data** removes demo records. The supplied evaluation answers remain separate from evidence passed to the agents.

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
