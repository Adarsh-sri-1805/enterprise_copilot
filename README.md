# Enterprise IT Incident Intelligence & Resolution Copilot

A local React and FastAPI workbench for VPN incident investigation. It includes incident and ticket management, persistent conversations, document and historical incident retrieval, log analysis, approval and recovery tracking, and downloadable PDF reports.

## Install and start on Windows

Use Python 3.12, uv, and Node 22.12+ or Node 24. From the project root:

```powershell
uv python install 3.12
uv venv --python 3.12 .venv
uv pip install --python .venv/Scripts/python.exe --index https://download.pytorch.org/whl/cpu --index-strategy unsafe-best-match -r requirements.txt
Copy-Item backend/.env.example backend/.env
.\.venv\Scripts\python.exe -m uvicorn backend.api:app --host 127.0.0.1 --port 8000
```

In a second terminal:

```powershell
Set-Location frontend
npm.cmd ci
npm.cmd run dev -- --port 5173
```

Open http://127.0.0.1:5173. The Vite proxy connects to FastAPI on port 8000. Open http://127.0.0.1:8000/docs for the API. Run `npm.cmd run build` in `frontend` to build production assets.

## Configure a provider

Set `COPILOT_PROVIDER` to `gemini` or `groq` in `backend/.env`, then set the matching `GEMINI_API_KEY` / `GEMINI_MODEL` or `GROQ_API_KEY` / `GROQ_MODEL`. Use a chat model ID available to your account. If Settings already has a provider saved, update it there and use **Test connection**. Keys entered in Settings stay on the backend until restart. The backend reads `.env` at the project root first and uses `backend/.env` for values still unset. Restart the backend after editing either file. AI execution requires a working model and key. Offline incident, retrieval, log and ticket features remain available.

The CPU embedding model may download weights on first use. If weights are already cached and the network is restricted, set `HF_HUB_OFFLINE=1` before starting the backend. SQLite defaults to `runtime/workbench.sqlite3` and FAISS indexes to `runtime/vector-index`.

## Investigate and resolve

1. Open **AI Copilot → New investigation**. Describe a problem or choose an existing incident. Select an affected device if known.
2. Watch the live stage timeline. Supply requested details or attach logs and reconsider the evidence. Ask follow-up questions about saved findings without restarting the full run.
3. Review hypotheses, traceable citations, simulated diagnostic results and the recommendation. Approve a demo action or mark a manual action complete.
4. Choose **Verify recovery**. For operator incidents, attach post-action telemetry with timestamps after the action was recorded. If telemetry is unavailable, explicitly describe observed recovery to record an operator-confirmed result.
5. Review the local support ticket when the investigation escalates. Download the persisted PDF from **Incident Details**.

**Run demo** on the Dashboard or Copilot opens any of the twelve synthetic VPN scenarios. Try **Upgrade blocked** for client remediation, **Expired credentials and unstable link** for competing causes, or **Unexplained disconnect** for insufficient evidence. Demo replay applies only after approval and only when the simulated action addresses the observed fault signatures. The after-telemetry stays outside initial retrieval and the public log list. Settings can reload the bundled evidence without deleting operator records or uploads.

## CrewAI and storage

- `backend/agent_flow.py` defines the intake, retrieval, investigation, diagnostic and resolution agents, structured tasks, bounded Crews, and conditional Flow routes. The action Flow exposes approval-gated recovery and local ticket creation.
- `backend/agent_runtime.py` stores stage progress, evidence references, approvals, outcomes and escalation in SQLite. The SSE route reads this journal. After restart, interrupted work can be retried from its persisted conversation.
- Existing backend services cover FAISS retrieval, historical similarity, asset inventory and log correlation. Agent tools are scoped to the associated incident. Synthetic evaluation labels are outside agent context.
- `frontend/src` contains the seven workbench pages. The Knowledge Base imports PDF, DOCX, Markdown and UTF-8 text.

Log uploads accept CSV or a JSON array with `timestamp,asset_id,level,event,message` and optional `code,connection`. TXT and LOG use pipe-delimited fields in this order:

```text
2026-10-05T09:20:00Z | SYN-001 | WARN | CLIENT_UNSUPPORTED | CLIENT_UNSUPPORTED | unknown | Client is below the supported baseline
```

Use ISO 8601 timestamps with an offset and `connected`, `disconnected` or `unknown` for connection state.

## Limitations

The workbench is designed for a single local backend process. Cancellation takes effect between bounded provider calls. Diagnostic tools read saved assets and telemetry. Recovery checks and local ticketing do not access enterprise systems. Gemini or Groq receives the incident context, supplied notes and selected evidence when AI execution is enabled. Image-only PDFs require OCR before import.

