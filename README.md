

<div align="center">

# Enterprise Copilot

**An AI-assisted IT support workbench for incident investigation, ticket management, evidence tracking, and knowledge-base search.**




Enterprise Copilot combines a React frontend, FastAPI backend, and CrewAI-powered workflows to help IT teams investigate technical issues, evaluate possible causes, recommend resolutions, and track outcomes.





<p align="center">
  <img src="https://img.shields.io/badge/React-19-61DAFB?logo=react&logoColor=black" />
  <img src="https://img.shields.io/badge/TypeScript-5-3178C6?logo=typescript&logoColor=white" />
  <img src="https://img.shields.io/badge/FastAPI-Python-009688?logo=fastapi&logoColor=white" />
  <img src="https://img.shields.io/badge/CrewAI-Agents-7B61FF" />
  <img src="https://img.shields.io/badge/Gemini-LLM-4285F4?logo=googlegemini&logoColor=white" />
  <img src="https://img.shields.io/badge/TiDB-Database-ED6C00" />
  <img src="https://img.shields.io/badge/Qdrant-Vector_DB-DC244C" />
  <img src="https://img.shields.io/badge/Vercel-Frontend-000000?logo=vercel&logoColor=white" />
  <img src="https://img.shields.io/badge/Render-Backend-46E3B7?logo=render&logoColor=black" />
</p>

## Live deployment

| Component | Platform | URL |
|---|---|---|
| Frontend | Vercel | [enterprisecopilot.vercel.app](https://enterprisecopilot.vercel.app) |
| Backend API | Render | [enterprise-copilot-avjf.onrender.com](https://enterprise-copilot-avjf.onrender.com) |
| Database | TiDB Cloud | MySQL-compatible |
| Vector database | Qdrant Cloud | `enterprise-copilot` collection |
| LLM | Gemini | `gemini-3.5-flash-lite` |
| Embeddings | Gemini | `gemini-embedding-001` · 768 dimensions |


</div>


The application is password-protected. The first request after backend inactivity can take up to a minute while Render wakes the service. The sidebar displays the active frontend build ID.


### Project Documentation/Report:


**[Enterprise Copilot – Project Report (Group 2)](Enterprise_Copilot_Report_Group_2.docx)**


## Features

- **AI-assisted investigations:** Analyse incidents, compare possible causes, and generate evidence-backed recommendations.
- **Multi-agent workflows:** Separate support, investigation, resolution, and ticket-management responsibilities.
- **RAG-powered knowledge search:** Retrieve relevant passages from uploaded technical documentation.
- **Evidence management:** Store original files, track provenance, and link AI-generated findings to supporting evidence.
- **Ticket management:** Create, assign, reprioritise, analyse, and close support tickets.
- **Diagnostic checks:** Run bounded, read-only checks against stored assets and telemetry.
- **Recovery verification:** Evaluate whether a proposed fix has restored stable access.
- **Live investigation progress:** Follow workflow stages through Server-Sent Events with polling fallback.
- **Incident reporting:** Generate PDF reports containing investigation outcomes.
- **Operational dashboard:** View incidents, ticket priorities, resolution trends, and activity from saved records.

## How it works

Consider a user reporting that their VPN disconnects shortly after connecting.

1. **Incident intake:** The operator reports the issue through the AI Assistant or creates a ticket. The backend saves the incident, conversation, and any attached logs.
2. **Evidence collection:** The workflow gathers device information, uploaded logs, and relevant knowledge-base passages using retrieval-augmented generation (RAG).
3. **Investigation:** The Investigation and Resolution Agent compares possible causes and selects appropriate diagnostic checks.
4. **Recommendation:** The system evaluates the recorded results and proposes a resolution. If evidence is insufficient, it can request more information.
5. **Human approval and recovery:** The operator carries out the fix outside the workbench, then supplies new evidence or an observation for recovery verification.
6. **Outcome persistence:** The application validates closure details, updates linked records, reflects the outcome on the dashboard, and makes the incident report available as a PDF.

The system distinguishes between AI-assisted reasoning and deterministic backend operations. Explicit commands such as assigning or closing a ticket are validated and executed by backend code rather than relying on an LLM to perform database writes.

## Agent architecture

The application uses CrewAI-based workflows with distinct responsibilities.

| Agent | Responsibility |
|---|---|
| IT Support Agent | Answers technical support questions using retrieved knowledge passages. |
| Investigation and Resolution Agent | Plans diagnostic checks, evaluates evidence, compares causes, and recommends actions. |
| Ticket Management Agent | Assesses incoming tickets and suggests priority and routing. |

The investigation workflow separates intake, retrieval, investigation, diagnostics, and resolution. Conditional Flow routes control how work proceeds, while bounded Crews handle structured agent tasks.

The action Flow supports approval-gated recovery and local ticket creation. Operators remain responsible for carrying out real-world fixes.

## Architecture

```mermaid
flowchart TD
    UI[React + Vite Frontend] --> API[FastAPI Backend]

    API --> ROUTER[Intent Routing]

    ROUTER -->|Support question| RAG[RAG Pipeline]
    RAG --> QDRANT[(Qdrant)]
    RAG --> SUPPORT[IT Support Agent]

    ROUTER -->|Investigation| FLOW[CrewAI Flow]
    FLOW --> INTAKE[Incident Intake]
    INTAKE --> RETRIEVAL[Evidence Retrieval]
    RETRIEVAL --> INVESTIGATION[Investigation Agent]
    INVESTIGATION --> DIAGNOSTICS[Diagnostic Checks]
    DIAGNOSTICS --> RESOLUTION[Resolution Agent]

    API -->|New ticket| QUEUE[Ticket Job Queue]
    QUEUE --> TRIAGE[Ticket Management Agent]
    TRIAGE -->|Technical investigation| FLOW

    API --> OPS[Validated Operations]

    SUPPORT --> DB[(TiDB / SQLite)]
    RESOLUTION --> DB
    QUEUE --> DB
    OPS --> DB
```

### Technology stack

| Layer | Technologies |
|---|---|
| Frontend | React 19, TypeScript, Vite |
| Backend | Python 3.12, FastAPI, Uvicorn |
| Agent framework | CrewAI |
| LLM provider | Google Gemini |
| Embeddings | `gemini-embedding-001` |
| Relational database | TiDB Cloud, SQLite |
| Vector database | Qdrant |
| Cache | Upstash Redis (optional) |
| ORM | SQLAlchemy, PyMySQL |
| Live updates | Server-Sent Events (SSE) |
| Authentication | HMAC-SHA256 signed bearer tokens |
| Monitoring | Sentry (optional) |
| Testing | pytest |
| Deployment | Vercel, Render |

## Retrieval-augmented generation

The Knowledge Base supports PDF, DOCX, Markdown, and UTF-8 text documents.

The retrieval pipeline:

1. Extracts text and divides documents into chunks.
2. Generates embeddings using the configured embedding provider.
3. Stores vectors and associated metadata in Qdrant.
4. Retrieves semantically similar passages for a query.
5. Applies ranking and deduplication before passing relevant context to the model.
6. Associates retrieved passages with citation IDs.

The default cloud configuration uses Gemini embeddings with 768 dimensions and Qdrant Cloud. Local development can use embedded Qdrant storage.

The application checks embedding signatures to prevent vectors generated by incompatible models or dimensions from being mixed. Changing the embedding model or dimensions requires a full reindex.

## Storage and data integrity

| Concern | Local configuration | Cloud configuration |
|---|---|---|
| Relational database | SQLite | TiDB Cloud / MySQL 8 |
| Vector database | Embedded Qdrant | Qdrant Cloud |
| Embeddings | Configured provider | Gemini |
| Cache | In-process cache | Optional Upstash Redis |

TiDB stores relational records and acts as the source of truth. Qdrant stores vectors and associated payloads. Its index can be rebuilt from relational data using the reindex command.

### Evidence integrity

Evidence is kept separate from AI-generated output.

- Original uploaded files are stored with SHA-256 hashes.
- Evidence provenance records the source and investigation that used it.
- Citations connect hypotheses, diagnostics, and recommendations to evidence IDs.
- Integrity checks rehash stored files and compare them with their original hashes.

`GET /api/investigations/{id}/evidence` returns the evidence trail with integrity checks.

## Investigation and recovery

Diagnostic tools operate on stored assets and uploaded telemetry. They do not contact real enterprise infrastructure.

The VPN investigation workflow can evaluate:

- VPN client version
- Network stability
- DNS resolution
- Authentication status
- VPN configuration
- Session timeout
- Gateway availability
- Connection status
- Recorded firewall events

Checks can run in parallel, with a maximum of four threads.

Recovery verification evaluates evidence collected after the proposed action. For telemetry-based verification, the expected sequence is:

1. `TUNNEL_UP`
2. `ACCESS_OK`
3. At least five minutes of stable connection without errors or disconnections.

If the evidence is insufficient, the result is inconclusive rather than automatically successful. Operators can supply additional evidence, request another recommendation, or escalate the issue.

## Ticket management

Tickets and incidents are separate records that can be linked.

- Incidents track technical problems, affected assets, investigations, and evidence.
- Tickets track ownership, priority, routing, and support-work status.
- New tickets can be assessed asynchronously.
- Ticket jobs are persisted in the database.
- Explicit commands such as assigning, reprioritising, or closing tickets use validated backend operations.

Example commands:

```text
Assign TKT-0002 to Network Infrastructure
Set priority of TKT-0002 to P2
```

Closure requires the necessary facts, including root cause, corrective action, and recovery confirmation. If information is missing, the Assistant asks for it rather than inventing values.

### Ticket Drafts for Insufficient Evidence

### Use Case Task

When an investigation cannot proceed reliably due to missing information or insufficient evidence, the system prepares a structured support ticket draft for the operator.

This use case handles two scenarios:

- **Needs Details (`needs_details`):** Essential incident information, such as the affected device, service, or error message, is missing. The Assistant asks follow-up questions to collect the required details.
- **Needs Logs (`needs_logs`):** The investigation requires additional logs before a reliable resolution can be recommended. The operator is prompted to attach the relevant logs or provide further information.

The workflow allows the operator to:

1. Answer clarification questions or provide additional evidence.
2. Review the generated support ticket draft.
3. Inspect available evidence, missing information, and troubleshooting already performed.
4. Create a real support ticket only after reviewing the draft.

The draft is never submitted automatically. The operator remains responsible for approving its submission.

### Implementation

The ticket-drafting workflow is implemented in `backend/ticket_draft.py` and integrated into the existing CrewAI investigation flow.

**1. Structured Draft Generation**

The system prepares a structured draft containing:

- Title, description, category, and priority.
- Affected system and device information.
- Observed symptoms and reported errors.
- Available evidence and missing information.
- Troubleshooting attempts and recommended next steps.

The API exposes the draft through `run.ticket_draft`, which the frontend displays in a **Support ticket draft** card.

**2. Separation of Facts and AI-Generated Content**

To prevent hallucinated ticket information:

- Factual fields such as priority, category, affected system, evidence IDs, and troubleshooting attempts are taken from stored records.
- The LLM generates only the descriptive wording, including the title, description, symptoms, missing-information details, and recommended next steps.
- Unknown evidence IDs are marked as `[unverified citation]`.
- Sensitive information, including passwords, API keys, and bearer tokens, is redacted.
- The model is instructed not to invent a confirmed root cause or claim that a fix has been performed.

**3. Interactive Clarification**

For `needs_details`, the system can ask the operator targeted follow-up questions to collect missing information.

- Supports suggested answers, custom responses, and an option to indicate that the information is unknown.
- Tracks previously answered information to avoid repeating questions.
- Limits clarification to five questions before recommending escalation.

**4. Failure Handling and Deterministic Fallback**

The workflow handles LLM failures without losing the investigation result:

- **Generated:** The LLM produces a response that passes schema validation.
- **Fallback:** If the LLM times out, errors, or returns invalid output, the system builds a draft using stored records only.
- **Failed:** If the required records cannot be read or the draft cannot be assembled, the draft is marked as failed with a user-friendly message.

Raw LLM output and internal error details are not exposed to the operator.

**5. Persistence and Revision Tracking**

Drafts and clarification state are persisted through `backend/agent_runtime.py`.

- Draft updates are saved transactionally.
- Revision numbers prevent stale updates from overwriting newer drafts.
- Changes are tracked, with recent revision history retained.
- Existing investigation results and clarification questions remain intact if draft generation fails.

**6. Frontend Integration and Ticket Creation**

The frontend displays the draft, its status, available information, missing details, and clarification prompts.

The operator can review the draft and explicitly select **Create support ticket** to submit it through the existing ticket-management workflow.

The draft itself remains separate from an actual support ticket. Investigations with sufficient evidence continue through the normal resolution workflow without generating a ticket draft.

### Updated Architecture - Ticket Draft Integration

The following architecture extends the existing investigation workflow with ticket-draft generation for insufficient-evidence scenarios.

```mermaid
flowchart LR
    UI["React Frontend"] --> API["FastAPI Backend"]
    API --> FLOW["CrewAI Investigation Flow"]

    FLOW --> INTAKE["Incident Intake"]
    INTAKE --> RETRIEVAL["Evidence Retrieval (RAG)"]
    RETRIEVAL --> INVESTIGATION["Investigation Agent"]
    INVESTIGATION --> DIAGNOSTICS["Diagnostic Checks"]
    DIAGNOSTICS --> RESOLUTION["Resolution Agent"]

    RESOLUTION --> DECISION{"Evidence sufficient?"}

    DECISION -->|Yes| NORMAL["Normal Resolution Workflow"]
    DECISION -->|needs_details| DETAILS["Clarification Questions"]
    DECISION -->|needs_logs| LOGS["Request Additional Logs"]

    DETAILS --> DRAFT["Ticket Draft Node"]
    LOGS --> DRAFT

    DRAFT --> VALIDATION["Schema Validation and Fallback"]
    VALIDATION --> PERSIST["Persist Draft and Revision State"]

    PERSIST --> DB[("TiDB / SQLite")]
    PERSIST --> CARD["Support Ticket Draft Card"]

    CARD --> OPERATOR{"Operator Decision"}
    OPERATOR -->|Create Ticket| TICKET["Create Local Support Ticket"]
    OPERATOR -->|Provide Details / Logs| RESUME["Update Investigation Context"]

    RESUME --> FLOW
    TICKET --> DB
    NORMAL --> DB
```

## Live updates and background execution

Investigations and ticket assessments can take several seconds, so they run in background execution paths.

- The API returns without waiting for the entire investigation.
- Run stages and progress are persisted in the database.
- Server-Sent Events stream updates to the frontend.
- The frontend polls every four seconds as a fallback if a proxy blocks the stream.
- Runs use leases and heartbeats to detect interrupted execution.
- Duplicate investigation launches return a conflict response.

The deployed backend uses one Uvicorn worker and is designed for a single backend process.

## Authentication and security

- Login uses a shared `APP_PASSWORD`.
- Authentication returns an HMAC-SHA256 signed bearer token valid for 12 hours.
- CORS is restricted to configured frontend origins.
- State-changing operations such as launch, approve, and verify validate the request's `Origin`.
- Long-lived tokens are never placed in URLs.
- SSE and download links use short-lived, path-scoped tickets valid for 60 seconds.
- Uploaded evidence is checked using SHA-256 hashes.
- Secrets are configured through deployment environment variables, not committed to Git.

The short-lived ticket mechanism exists because browser EventSource and ordinary download links cannot attach custom Authorization headers.

**Important:** Remediation is simulated in the demo environment. Real-world fixes must be performed by an operator outside the workbench.

## Getting started

### Prerequisites

- Python 3.12
- Node.js 22.12+ or 24
- [uv](https://docs.astral.sh/uv/)
- A configured AI provider if AI-generated answers and investigations are required

### 1. Clone the repository

```bash
git clone <repository-url>
cd enterprise_copilot
```

### 2. Set up the backend

```powershell
uv python install 3.12
uv venv --python 3.12 .venv
uv pip install --python .venv/Scripts/python.exe -r requirements.txt -r requirements-dev.txt
```

Create environment files:

```powershell
if (-not (Test-Path .env)) {
    Copy-Item .env.example .env
}

if (-not (Test-Path backend/.env)) {
    Copy-Item backend/.env.example backend/.env
}
```

Start FastAPI:

```powershell
.\.venv\Scripts\python.exe -m uvicorn backend.api:app --host 127.0.0.1 --port 8000
```

### 3. Set up the frontend

Open a second terminal from the repository root:

```powershell
npm.cmd --prefix frontend ci
npm.cmd --prefix frontend run dev -- --port 5173
```

Open:

- Workbench: http://127.0.0.1:5173
- API documentation: http://127.0.0.1:8000/docs

Vite forwards frontend API requests to FastAPI.

### 4. Build the frontend

```powershell
npm.cmd --prefix frontend run build
```

## AI provider configuration

Set `COPILOT_PROVIDER` to one of the supported providers.

| Provider | Setting | Required variables |
|---|---|---|
| Offline | `offline` | None |
| Gemini | `gemini` | `GEMINI_API_KEY`, `GEMINI_MODEL` |
| Groq | `groq` | `GROQ_API_KEY`, `GROQ_MODEL` |
| OpenRouter | `openrouter` | `OPENROUTER_API_KEY`, `OPENROUTER_MODEL` |

The backend reads environment variables from the process first, then the project-root `.env`, and finally `backend/.env` for values that remain unset.

Restart FastAPI after editing environment files. Provider keys entered through Settings are held in backend memory until restart; environment variables are used for persistent configuration.

AI-generated answers and investigations require a working provider and API key. Offline incident, retrieval, log, and ticket operations remain available where their required local services are configured.

### Local embeddings

For fully offline embeddings, install `requirements-local.txt` and set:

```env
EMBEDDING_PROVIDER=local
```

This installs PyTorch and sentence-transformers, approximately 700 MB.

### Reindexing

Changing the embedding model or dimensions requires a full vector reindex:

```powershell
.\.venv\Scripts\python.exe -m backend.manage reindex --recreate
```

## Database management

Useful management commands:

```powershell
# Check configured services
.\.venv\Scripts\python.exe -m backend.manage check --probe

# Create missing database tables
.\.venv\Scripts\python.exe -m backend.manage init-db

# Preview SQLite migration
.\.venv\Scripts\python.exe -m backend.manage migrate-sqlite --source runtime/workbench.sqlite3 --dry-run

# Rebuild the vector index
.\.venv\Scripts\python.exe -m backend.manage reindex
```

`init-db` creates missing tables; it does not replace a reviewed database migration. Always back up data before migration. Never run test or migration commands against production data without explicitly reviewing the operation.

## Deployment

### Backend: Render

The Render Blueprint uses:

```bash
uvicorn backend.api:app --workers 1
```

- Health check: `/api/health`
- Configure secrets in the Render dashboard.
- Set `CORS_ORIGINS` to include the deployed frontend URL.
- Automatic deployment is triggered by Git pushes.

### Frontend: Vercel

Set `VITE_API_URL` to the deployed Render backend URL.

Deploy from inside the `frontend/` directory:

```powershell
cd frontend
npx vercel --prod
```

Deploying from the repository root can cause Vercel to detect the backend instead of the frontend.

## Testing

Run the default automated test suite:

```powershell
.\.venv\Scripts\python.exe -m pytest tests -q
```

The default suite uses a fake LLM, fake embedding provider, and in-memory vector storage to test application workflows without requiring real cloud services.

### TiDB integration tests

Use a dedicated empty test database:

```powershell
$env:TEST_DATABASE_URL = "mysql+pymysql://<user>:<password>@<host>:4000/<empty_test_db>"
.\.venv\Scripts\python.exe -m pytest tests -q
```

### Cloud integration tests

Configure the required cloud credentials and explicitly enable cloud tests:

```powershell
$env:RUN_CLOUD_TESTS = "1"
.\.venv\Scripts\python.exe -m pytest tests\test_cloud_integration.py -v -rs
```

Cloud tests may be skipped when required credentials are unavailable. Never point test commands at production data.

## Limitations

- The backend is designed for a single process and one Uvicorn worker.
- Cancellation takes effect between bounded provider calls.
- Diagnostic tools read saved assets and telemetry; they do not access live enterprise infrastructure.
- Recovery verification and ticketing operate within the workbench.
- Real-world remediation is not executed automatically.
- The free Render deployment can experience cold starts.
- AI execution sends incident context, user notes, and selected evidence to the configured LLM provider.
- Image-only PDFs require OCR before import.
- Semantic search requires a working embedding provider and credentials.

### Log format

CSV and JSON-array logs use:

`timestamp`, `asset_id`, `level`, `event`, and `message`

Optional fields include `code` and `connection`.

TXT and LOG files accept pipe-delimited records in this order:

```text
2026-10-05T09:20:00Z | DEVICE-001 | WARN | CLIENT_UNSUPPORTED | CLIENT_UNSUPPORTED | unknown | Client is below the supported baseline
```

Use ISO 8601 timestamps with timezone offsets. Connection states must be `connected`, `disconnected`, or `unknown`.

### Knowledge ingestion limits

Default limits:

- Maximum file size: 30 MB
- Maximum PDF pages: 750
- Maximum extracted characters: 2 million

These can be configured using:

- `KNOWLEDGE_UPLOAD_MB`
- `KNOWLEDGE_MAX_PAGES`
- `KNOWLEDGE_MAX_CHARS`

## Future improvements

- Integrations with real VPN gateway APIs.
- ServiceNow and Jira integration with change approval.
- Additional investigation domains such as email, Wi-Fi, and SSO.
- Role-based authentication instead of a shared password.
- A durable distributed job queue using Redis and Celery.
- An evaluation dashboard for recommendation accuracy.
- Fine-tuned or self-hosted language models.


## Demo workflow

To explore the application:

1. Start with a fresh database or select **Run demo** to load labelled synthetic data.
2. Open an issue in the AI Assistant.
3. Answer follow-up questions or attach relevant logs.
4. Review the recommended action and its supporting evidence.
5. Approve the demo action or record completion of a manual fix.
6. Select **Verify recovery** and provide post-action telemetry or an explicit recovery observation.
7. Track the linked ticket and incident through the dashboard.
8. Download the incident PDF from Incident Details.

The supplied evaluation labels are kept separate from evidence passed to agents.

---

<p align="center">
  <strong>Enterprise Copilot</strong><br/>
  AI-assisted incident intelligence and IT support.
</p>
