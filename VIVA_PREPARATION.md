# Enterprise IT Copilot — Viva Preparation

Short answers you can speak aloud. **Bold** lines are the key points to remember.

---

## Part 1: Project basics

**Q1. What is your project in one line?**
An AI copilot that investigates VPN incidents with multiple CrewAI agents. Every finding is grounded in real evidence, a human approves each fix before it happens, and recovery is verified from telemetry.

**Q2. What problem does it solve?**
IT support staff spend a long time reading VPN logs, runbooks and old tickets by hand. The copilot collects that evidence automatically, suggests causes, runs checks and recommends a fix with citations. This cuts investigation time, while the final decision stays with a human.

**Q3. Who is the user?**
An IT support operator or helpdesk engineer.

**Q4. What makes it different from a simple chatbot?**
- **Structured multi-agent workflow:** intake → retrieval → investigation → diagnostics → resolution.
- **Evidence-grounded:** every claim cites an evidence ID. Fake IDs become `[unverified citation]`.
- **Human-in-the-loop:** nothing is "fixed" without Approve.
- **Verification:** recovery is checked against telemetry, not just assumed.
- **Audit trail:** SHA-256 hashes, provenance and a PDF report.

**Q5. What is the scope / domain?**
VPN incidents: disconnects, idle timeouts, authentication failures, DNS, gateway, client version and firewall.

---

## Part 2: Tech stack

**Q6. List your tech stack.**
- Frontend: React 19, TypeScript and Vite, hosted on Vercel.
- Backend: FastAPI (Python 3.12) with Uvicorn, hosted on Render.
- Agents: CrewAI.
- LLM: Google Gemini (gemini-3.5-flash-lite).
- Embeddings: gemini-embedding-001 (768 dimensions).
- Relational database: TiDB Cloud (MySQL-compatible), accessed with SQLAlchemy and PyMySQL.
- Vector database: Qdrant Cloud.
- Optional: Upstash Redis cache and Sentry.
- Tests: pytest.

**Q7. Why FastAPI?**
It is async, fast, generates OpenAPI (Swagger) docs automatically at /docs, uses Pydantic validation built in, and has easy dependency injection for auth. It is also Python, so it sits in the same language as CrewAI.

**Q8. Why React + Vite?**
React gives a component-based UI. Vite gives very fast dev builds and small production bundles. TypeScript catches API type mistakes at compile time.

**Q9. Why TiDB instead of plain MySQL or SQLite?**
TiDB Cloud has a free serverless tier, speaks the MySQL protocol (so SQLAlchemy and PyMySQL work unchanged) and scales horizontally. SQLite is still used for local development. There is a `migrate-sqlite` command that copies data and opens the source read-only.

**Q10. Why Qdrant?**
It is a dedicated vector database with a free cloud tier, payload filtering (kind, category) and the same client API for cloud and local embedded mode. We moved from FAISS to Qdrant because FAISS lives in memory and is lost on restart, and Render Free has only 512 MB of RAM.

**Q11. Why Gemini embeddings via API instead of a local model?**
A local sentence-transformers model needs PyTorch, which takes hundreds of MB of RAM and does not fit Render Free. With an API there is no torch in production, and documents and queries always use the same model and dimension (768).

**Q12. Why Render + Vercel?**
Both have free tiers. Vercel is a CDN for static frontends. Render runs a long-lived Python process, which background agent threads and SSE streams need. Vercel serverless functions would time out.

---

## Part 3: AI and agents

**Q13. What is CrewAI?**
A Python framework for multi-agent systems. You define Agents (role, goal, backstory), Tasks (what to produce) and a Crew (which runs them). A Flow adds event-driven routing between steps (`@start`, `@router`, `@listen`).

**Q14. Name your agents.**
- Incident Intake Agent
- Knowledge Retrieval Agent
- Investigation Agent
- Diagnostic Agent
- Resolution Agent
- IT Support Agent (follow-up questions)

**Q15. How many LLM calls does one investigation make?**
**Two.**
1. `InvestigationPlan`: hypotheses, up to 4 checks, candidate actions, clarification.
2. `EvaluatedResolution`: likely issue, comparison of solutions, recommendation and disposition.

The diagnostic checks in between are plain Python tools, not LLM calls. This keeps the cost and latency low.

There is one exception. If the investigation stops because the evidence is insufficient, a third call (`TicketDraftText`) writes the wording of a ticket draft (see Q22a). Normal investigations still make only two calls.

**Q16. How do you make the LLM return reliable structured data?**
- Each task has a Pydantic schema. The JSON schema goes into the prompt, and the output is validated.
- If validation fails, the prompt is retried **once** with the exact error locations.
- If it fails again, the run fails **visibly**. We never invent default values.

**Q17. What is RAG and how did you implement it?**
Retrieval-Augmented Generation means fetching relevant documents and putting them into the prompt, so the model answers from our data instead of its memory. Our pipeline:
1. Documents are split into chunks of 900 characters with 120 overlap.
2. Each chunk is embedded with Gemini (768 dims, L2-normalised) and stored in Qdrant.
3. A query is embedded the same way, and the top-5 most similar chunks are returned.
4. The passages go into the prompt with citation IDs like `DOC-0005 · Runbook · chunk 5`.

**Q18. Why chunk overlap?**
So that a sentence split at a chunk boundary still appears whole in at least one chunk, which improves retrieval.

**Q19. How do you prevent hallucination?**
- The model only sees the supplied evidence and is told to "cite only supplied evidence IDs".
- After generation, every cited ID is checked against the database. Unknown IDs are dropped or marked `[unverified citation]`.
- Recovery is decided by telemetry, not by the LLM.
- The prompts say: "never claim a server-side cause is confirmed without independent telemetry."

**Q20. What are the diagnostic tools?**
Nine read-only checks:
- check_vpn_client_version
- check_network_stability
- check_dns_resolution
- check_authentication_status
- check_vpn_configuration
- check_session_timeout
- check_gateway_availability
- check_connection_status
- check_recorded_firewall_events

They analyse stored evidence only. They never contact real infrastructure. They run in parallel with up to 4 threads.

**Q21. How is recovery verified?**
After the approved fix's timestamp, the telemetry must show TUNNEL_UP, then ACCESS_OK, and then at least **5 minutes of stable connection** with no error or disconnect.
- If all of that holds, the result is pass and the incident is Resolved.
- If an error appears, the result is fail.
- If there is not enough data, the result is inconclusive.

**Q22. What happens if the recommendation is wrong?**
The operator clicks Reject and then asks for an alternative. The resolution agent must not repeat a failed or rejected action. The operator can also escalate, which creates a support ticket through the `create_support_ticket` tool.

**Q22a. What happens when there is not enough evidence to answer?**
The investigation pauses in one of two states:
- `needs_details`: the agent needs an essential detail, such as which device or since when.
- `needs_logs`: the resolution step decides it needs logs before recommending anything.

In both cases a **ticket-draft node** (`backend/ticket_draft.py`) prepares a structured help-desk ticket **draft**:
- title, description, category, priority, affected system
- observed symptoms, available evidence, missing information
- troubleshooting so far, recommended next steps
- `status: "draft"`

The API returns it as `run.ticket_draft`, and the UI shows it in a "Support ticket draft" card. It is **never submitted automatically**; the operator still clicks "Create support ticket" to make a real one.

**Q22b. How do you stop the ticket draft from making things up?**
- **Facts come from records, not from the LLM:** priority, category, affected system, evidence IDs and troubleshooting attempts are copied from the database. The LLM writes only the wording: title, description, symptoms, missing information and next steps.
- The prompt forbids naming a root cause or claiming any fix was done.
- Evidence IDs that are not on record become `[unverified citation]`. Secrets such as API keys, bearer tokens and passwords are redacted.
- Missing information recorded by the system is always listed first. For example, if no device logs are attached, the draft says so.

**Q22c. What if the LLM fails while writing the draft?**
There are three levels:
1. **Generated:** the LLM output passes schema validation (one repair retry is allowed).
2. **Fallback:** if the LLM times out, errors, or returns invalid JSON, a draft is built only from the stored records, with a notice saying automatic drafting failed. Raw LLM output and error text are never shown; only the error type is logged.
3. **Failed:** if even the records cannot be read, the run stores `status: "failed"` with a friendly message.

In every case the investigation result and the agent's question stay unchanged. Cancelling the run is never swallowed.

**Q22d. Why did you not add LangGraph for this?**
The project already uses a CrewAI Flow, and the state lives in `AgentRun.data_state`. Adding a second orchestration framework would duplicate routing and state. The node is a single function, called at the two points where the Flow already pauses. The API change is additive: one optional field, `ticket_draft`, so existing clients do not break.

---

## Part 4: Working / flow

**Q23. Explain the full flow of one demo.**
1. Run demo → `POST /api/copilot/launch` creates an incident, a conversation and a run.
2. The run is stored in the DB queue, and a background worker thread picks it up.
3. Retrieval collects logs, KB passages and historical incidents, saved as evidence with SHA-256 hashes.
4. The Investigation Agent produces hypotheses and chooses checks.
5. The checks run.
6. The Resolution Agent recommends a fix, and the status becomes Awaiting Confirmation.
7. The operator clicks Approve, then Verify. The telemetry check passes and the incident becomes Resolved.
8. Follow-up questions are answered by the IT Support Agent using RAG.
9. A PDF report can be downloaded.

**Q24. How does the UI show live progress?**
With **Server-Sent Events (SSE)**. Each stage is written to the database, and an in-process counter is bumped. The SSE endpoint sends new state only when the counter changes. If a proxy blocks the stream, the frontend falls back to **polling every 4 seconds**.

A stream lasts at most 15 minutes, or less if a proxy cuts it. When it closes, the frontend itself opens a new stream with a **fresh ticket**. It waits 3 seconds, doubles the wait on each failure, and stops doubling at 30 seconds. Every new stream starts with a full snapshot, so no update is lost.

**Q25. Why SSE and not WebSockets?**
Updates go only from the server to the client. SSE is simpler, works over plain HTTP, and reconnects automatically. Commands go through normal POST requests.

**Q26. Why does the work run in a background thread instead of inside the request?**
An investigation takes 10–60 seconds. Doing it in a background worker means the HTTP request returns immediately, and the UI follows the progress through SSE. The queue is stored in the DB, so the state survives page reloads.

**Q27. What happens if the server restarts during an investigation?**
Runs hold a **lease with heartbeats**. On startup, any run without a live lease is marked **interrupted**, never "succeeded". The operator can click Retry.

**Q28. Why only one worker / one concurrent investigation?**
Render Free has 0.1 CPU and 512 MB of RAM. The run supervisor and live counter are per-process, so one Uvicorn worker keeps them consistent.

---

## Part 5: Database and data

**Q29. Main tables?**
- Incidents, conversations, messages.
- Investigations, hypotheses, diagnostics, resolutions.
- Evidence, plus evidence_artifacts, evidence_provenance and evidence_citations.
- Documents, document_chunks, historical_incidents.
- Log_files, log_events.
- Tickets, ticket_jobs.
- Agent_runs, agent_stages, agent_executions, agent_run_leases, agent_escalations.
- Settings, activity.

That is about 30 tables in total.

**Q30. What is evidence provenance?**
For each evidence record we store:
- which investigation collected it,
- where it came from,
- which agent collected it,
- the SHA-256 hash of its content at that time.

Citations link each AI statement to the evidence IDs it relies on. This gives a full audit trail.

**Q31. Why SHA-256?**
To detect tampering. The original uploaded log bytes are hashed when stored. `/api/evidence/.../verify` re-hashes them and compares. Any change gives a different hash.

**Q32. Where are the vectors and where is the text?**
- Text and metadata live in TiDB (the source of truth).
- Vectors plus a small payload live in Qdrant.
- `manage reindex` rebuilds Qdrant from TiDB. A `vector_index_state` table tracks what is already indexed.

---

## Part 6: Security

**Q33. How is the app protected?**
- A shared password (`APP_PASSWORD`). Login returns an **HMAC-signed token** valid for 12 hours, sent as `Authorization: Bearer`.
- CORS allows only the Vercel origin.
- Secrets live only in the environment variables of Render and Vercel, never in Git.

**Q34. What is the "ticket" in your auth?**
The browser's EventSource and plain download links **cannot send headers**. Putting the 12-hour token in the URL would leak it into logs and browser history. So the frontend gets a **60-second, path-scoped ticket** from `POST /api/auth/ticket`, and only that ticket goes in the URL. It works only for that one path and expires quickly.

The ticket is checked only when the stream **opens**, so a stream that has already been accepted keeps running after the ticket expires. That is also why every reconnect needs a new ticket.

**Q34a. Why not just make the ticket last longer, so reconnects work?**
That would weaken security, because a URL leaked from a log or a proxy would stay usable for longer. Instead, the client asks for a new ticket each time it connects. Security stays the same and the 401 errors stop.

**Q35. What is the operator-origin check / DNS rebinding?**
State-changing commands (launch, approve, verify) require the `Origin` header to be localhost or a configured frontend URL. We never trust the `Host` header, because in DNS rebinding an attacker's domain resolves to our server and sends a matching Host. We added a test for this case.

**Q36. Is the remediation real?**
No. It is **simulated**, and only on synthetic demo incidents. The tools are read-only. This is deliberate for safety: in production, a real action would go through change-management.

---

## Part 7: Testing and deployment

**Q37. How did you test it?**
- pytest suite: **109 passing tests** covering agents, the ticket-draft node, auth and CORS, database, evidence, retrieval, SSE, vector store and migration.
- A **FakeLLM** replaces Gemini, so tests are deterministic and free.
- 4 opt-in cloud tests check the real Gemini, TiDB, Qdrant and Upstash.
- End-to-end manual testing on the live deployment.

**Q38. Give an example of a test.**
- `test_persistently_incomplete_output_fails_visibly`: the fake LLM keeps returning incomplete JSON, and the run must end in error rather than invent values.
- `test_ticket_opens_only_its_own_path`: a ticket for one path is rejected on another path.
- `test_malformed_model_output_gives_fallback_draft`: the fake LLM returns broken JSON for the ticket draft twice. The run must keep its question, the draft must be a fallback, and the raw output must not appear anywhere.
- `test_normal_investigation_has_no_ticket_draft`: with enough evidence there is no draft, and still only two LLM calls.

**Q39. How is it deployed?**
- **Backend:** `render.yaml` Blueprint. It runs `pip install -r requirements.txt` and starts `uvicorn backend.api:app --workers 1`, with health check `/api/health` and auto-deploy on Git push.
- **Frontend:** Vercel builds the `frontend/` folder with `VITE_API_URL` pointing to Render.
  - Live URL: https://enterprisecopilot.vercel.app
  - Deployed with the Vercel CLI (`npx vercel --prod`), run from inside `frontend/`. Running it from the repo root fails: Vercel sees `backend/api.py` and tries to deploy a FastAPI app.
- The Vercel URL must also be listed in `CORS_ORIGINS` on Render. Otherwise the browser blocks every call.
- Secrets are entered in the dashboards.

**Q39a. How do you know which version is live?**
The sidebar shows the build id: "Hosted workspace · `<commit>`". Vite reads `VERCEL_GIT_COMMIT_SHA` at build time, and a CLI build shows `local` instead. We added this after the site kept serving an old frontend build without us noticing.

**Q40. What problems did you face, and how did you fix them?**
- **Memory:** PyTorch and FAISS did not fit in 512 MB. Fix: API embeddings and Qdrant.
- **Data lost on restart:** SQLite on Render's disk is ephemeral. Fix: TiDB Cloud.
- **"Use the local workbench origin" error on Vercel:** the operator check allowed only localhost. Fix: allow the configured CORS origins.
- **Follow-up questions crashed (KeyError 'support'):** a merge dropped the agent entry. Fix: restored it and added tests.
- **Screen stuck on "Request received":** the SSE stream was not reaching the browser through the proxy. Fix: 4-second polling fallback.
- **Token in URLs:** a security risk. Fix: short-lived path-scoped tickets.
- **LLM sometimes omitted JSON fields:** Fix: one repair retry with the validation errors, otherwise fail visibly.
- **401 on the live-events stream** (`GET /conversations/{id}/events` returned 401 while `GET /conversations/{id}` returned 200). There were two causes:
  1. **Stale frontend deployment.** Vercel was not linked to the GitHub repo, which is owned by a teammate, so pushes never redeployed it. The old build still sent `?access_token=`, which the new backend correctly refuses. We found this by downloading the live JavaScript bundle and searching it. Fix: deploy with the Vercel CLI and show the build id in the sidebar.
  2. **Browser auto-reconnect reused an expired ticket.** When a stream ends, `EventSource` reconnects by itself to the **same URL**, but the 60-second ticket in it has expired. Fix: on any stream error we close it ourselves and reconnect with a new ticket.

  We proved the second cause in a local Chrome test with a 70-second stream limit. The old code logged a 401 on every reconnect; the fixed code had zero 401s in 160 seconds.

**Q40a. What did you learn from that bug?**
- Check what is actually deployed, not just the code in Git.
- Browser APIs have hidden behaviour, such as EventSource auto-reconnect.
- Fix the root cause instead of weakening security. We did not lengthen the ticket or put the long-lived token back in the URL.

---

## Part 8: Limitations and future work

**Q41. Limitations?**
- Remediation is simulated.
- Only the VPN domain is covered.
- The free tier has cold starts (the first request after idle is slow).
- One investigation runs at a time.
- It relies on an external LLM API (latency, quota).
- Linux memory use was not formally measured.

**Q42. Future scope?**
- Real integrations (VPN gateway APIs, ServiceNow/Jira tickets) with change approval.
- More domains: email, Wi-Fi, SSO.
- Role-based users instead of a shared password.
- A durable job queue (Redis or Celery) for many workers.
- An evaluation dashboard for recommendation accuracy.
- Fine-tuned or self-hosted models.

**Q43. How would you scale it?**
- Move the queue out of the process (Redis or Celery), so multiple workers and instances can run.
- Use Redis pub/sub for live events.
- Scale TiDB and Qdrant on paid tiers.
- Add a cache for embeddings and search results (Upstash is already supported).

---

## Part 9: Quick definitions (rapid-fire)

| Term | One-line answer |
|---|---|
| LLM | A large language model that predicts text; here Gemini. |
| Embedding | A vector of numbers representing meaning; similar texts have nearby vectors. |
| Cosine similarity | The angle-based similarity between two vectors; used in Qdrant search. |
| Vector database | A database optimised for nearest-neighbour search over embeddings. |
| RAG | Retrieve relevant documents, then generate an answer grounded in them. |
| Agent | An LLM with a role, goal and tools that performs a task. |
| Hallucination | The model stating something not supported by data. |
| Pydantic | Python data validation using type hints. |
| ORM | Object-Relational Mapper; SQLAlchemy maps classes to tables. |
| CORS | A browser rule controlling which websites may call an API. |
| HMAC | A hash-based signature proving a token was issued by the server. |
| SSE | Server-Sent Events: a one-way live stream from server to browser over HTTP. |
| SHA-256 | A cryptographic hash; any change in the data changes the hash. |
| Human-in-the-loop | A human must approve before the AI's action is taken. |
| Idempotent | Repeating the operation gives the same result (for example, a ticket is reused, not duplicated). |
| Cold start | The delay when a sleeping free-tier server wakes up. |
| EventSource | The browser API for SSE. It reconnects automatically to the same URL. |
| Exponential backoff | Wait longer after each failed retry (3 s, 6 s, 12 s … up to 30 s), so a down server is not flooded. |
| Preflight (OPTIONS) | The request a browser sends before a cross-origin call, to ask whether CORS allows it. |
| Stale deployment | The live site runs older code than the repository. |
| Ticket draft | A help-desk ticket prepared for review but not submitted; status stays "draft". |
| Deterministic fallback | A result built by plain code from stored data when the LLM fails, so the output never depends on the model. |
