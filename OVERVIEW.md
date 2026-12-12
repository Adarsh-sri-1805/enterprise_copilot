# Project Overview — Enterprise IT Incident Copilot

A local web app that helps IT support investigate and resolve **VPN incidents**. You describe a problem, and a team of AI agents reads the device's logs, searches the knowledge base and past incidents, finds the likely root cause, recommends a fix, and, after you approve it, verifies the recovery. It runs on your machine with zero setup, or on free cloud tiers (Vercel + Render + TiDB Cloud + Qdrant Cloud + Gemini), see [RENDER_VERCEL_DEPLOYMENT.md](RENDER_VERCEL_DEPLOYMENT.md). Locally, only the AI and embedding calls go out, to Gemini (or Groq for the LLM).

For full install steps, see [README.md](README.md).

## Tech stack

| Layer | Tools |
|---|---|
| Frontend | React 19, TypeScript, Vite, Tailwind CSS, Recharts |
| Backend | FastAPI (Python 3.12), SQLAlchemy: SQLite locally, TiDB Cloud / MySQL 8 in the cloud |
| AI agents | CrewAI, with Gemini or Groq as the LLM provider |
| Search | Gemini `gemini-embedding-001` embeddings (768-d) + Qdrant (embedded locally, Qdrant Cloud in production) |
| Cache | Upstash Redis (optional; in-process fallback) |
| Ops | JSON structured logs, optional Sentry, SHA-256 evidence traceability |
| Documents | PyMuPDF (PDF), python-docx (DOCX), PDF report export |

## How an investigation works

```
Operator describes problem
        │
        ▼
1. Intake Agent         → understands and classifies the incident
2. Retrieval Agent      → searches knowledge base, past incidents, device logs
3. Investigation Agent  → ranks root-cause hypotheses with citations
4. Diagnostic Agent     → runs simulated checks (client, connection, config, gateway)
5. Resolution Agent     → recommends a fix
        │
        ▼
Operator approves the fix → Verify recovery → resolved, or escalated with a ticket
```

The investigation runs in the background. The UI shows each stage live (via SSE) as it completes. After it finishes, you can ask follow-up questions in the same conversation without re-running everything.

## App pages

- **Dashboard**: incident overview and charts
- **AI Copilot**: start investigations, watch the timeline, approve fixes, ask follow-ups
- **Incidents**: incident list and details, PDF report download
- **Knowledge Base**: import troubleshooting docs (PDF, DOCX, Markdown, text)
- **Log Analyzer**: upload and inspect log files (CSV, JSON, TXT/LOG)
- **Tickets**: local support tickets created on escalation
- **Settings**: AI provider, model, API key, retrieval tuning

## Project layout

```
enterprise_copilot/
├── .env                 # your local config and API keys (git-ignored)
├── .env.example         # template for .env
├── backend/
│   ├── api.py           # main REST API (incidents, logs, tickets, settings)
│   ├── agent_api.py     # copilot launch, commands, live events, reports
│   ├── agent_flow.py    # CrewAI agents, tasks and routing
│   ├── agent_runtime.py # background work queue, run leases, stage journal
│   ├── provider.py      # Gemini / Groq connection
│   ├── retrieval.py     # document chunking, incremental vector sync, search
│   ├── embeddings.py    # Gemini / OpenAI-compatible / local embedding providers
│   ├── vector_store.py  # Qdrant collection management and search
│   ├── evidence.py      # raw evidence, provenance and citations (SHA-256)
│   ├── auth.py          # password sign-in, tokens, CORS-friendly access gate
│   ├── cache.py         # Upstash Redis REST cache with graceful fallback
│   ├── observability.py # structured logging, redaction, Sentry
│   ├── manage.py        # init-db, check, migrate-sqlite, reindex
│   ├── logs.py          # log parsing and summaries
│   ├── diagnostics.py   # simulated read-only diagnostic checks
│   ├── report.py        # PDF incident report
│   ├── demo.py          # loads the synthetic demo data
│   └── config.py, db.py # settings and database setup
├── frontend/src/        # React app (pages/, components/)
├── datasets/            # synthetic VPN scenarios and evaluation labels
├── tests/               # mock test suite + opt-in real cloud tests
├── render.yaml          # Render Blueprint (backend)
└── runtime/             # local SQLite database and Qdrant data (git-ignored)
```

## Configuration

Settings live in `.env` at the project root:

```
COPILOT_PROVIDER=gemini          # offline, gemini or groq
GEMINI_MODEL=<model id>
GEMINI_API_KEY=<your key>
```

Only the selected provider needs a key. Restart the backend after editing `.env`.

**Note:** values saved on the Settings page override `.env`. If you save Settings with an empty Model field, investigations fail with "Configure Gemini or Groq…". Keep the model filled in there.

## Running it

```powershell
# Terminal 1: backend (http://127.0.0.1:8000, API docs at /docs)
.\.venv\Scripts\python.exe -m uvicorn backend.api:app --host 127.0.0.1 --port 8000

# Terminal 2: frontend (http://127.0.0.1:5173)
cd frontend; npm.cmd run dev -- --port 5173
```

## Demo data

On first start, the app loads synthetic data: 12 VPN incident scenarios, 20 devices (SYN-001 to SYN-020), 40 historical cases, 10 knowledge-base articles and about 1,000 log events. Use **Run demo** to open a scenario. Root causes include an outdated client, an unstable link, expired MFA, DNS failure, idle timeout, a wrong profile, expired credentials and an unreachable gateway. Some scenarios are built to test competing causes or too little evidence.

## Limitations

- One backend process (one uvicorn worker). A single shared password protects a deployment; there are no per-user accounts.
- Diagnostics and recovery checks are simulated and never touch real enterprise systems.
- When AI is enabled, incident details and selected evidence are sent to Gemini or Groq. Knowledge-base text is sent to the embedding API. On Gemini's free tier Google may use submitted content to improve its products.
- Image-only PDFs need OCR before import.
