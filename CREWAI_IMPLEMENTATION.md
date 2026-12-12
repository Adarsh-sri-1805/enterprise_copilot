# CrewAI implementation

## Source map

| Source | Implementation |
| --- | --- |
| `backend/crew_tasks.py` | `reason` constructs the IT Support, Investigation and Resolution, or Ticket Management Agent. It runs one Crew and Task for the requested role and validates the JSON output against the supplied Pydantic schema. Delegation and tracing are disabled. |
| `backend/support.py`, `backend/agent_api.py` | `intent` and `route_message` select the path. `passages` retrieves short knowledge passages and `answer` runs the support task. Greeting, status and the ticket write are ordinary Python. |
| `backend/agent_flow.py` | `execute_flow` defines the conditional `IncidentFlow`. `InvestigationPlan` bounds candidates and check selection. The resolution task consumes the stored results. `execute_guarded_action` defines the action Flow for ticket escalation and recovery. |
| `backend/agent_telemetry.py`, `backend/diagnostics.py` | Read-only check implementations and deterministic recovery verification. IncidentFlow calls the selected version, network, DNS, authentication, configuration, session, gateway, and connection CrewAI tools through bounded worker threads. |
| `backend/workflow.py`, `backend/retrieval.py` | Scoped evidence collection, historical retrieval, reusable CPU embeddings and persistent FAISS. `query_embedding` caches repeated queries. |
| `backend/ticket_jobs.py` | `TicketJob`, `enqueue`, `claim`, and `process` handle the durable priority queue. The Ticket Management Agent produces an `Assessment`. Python enforces the critical priority floor, persists overrides, and starts technical investigations when applicable. |
| `backend/provider.py` | Pooled HTTPX transport, sanitized error categories, request deadlines, and retries. `crewai_llm` adapts Gemini, Groq, or OpenRouter through CrewAI's `BaseLLM`. |
| `backend/agent_runtime.py`, `backend/agent_db.py` | SQLite-backed runs, stages, validated citations, candidates, approval, verification and escalation records. |

## Operational commands and verification

`backend/operations.py` implements `parse_operation`, `targets`, and `execute`. FastAPI uses a single write transaction for the operator message, validated changes, outcome notes, and confirmation. Priority floors, linked-record validation, and status transitions run in Python and require no LLM. The existing CrewAI escalation and telemetry tools remain in `backend/agent_flow.py`.

- A closure with missing details records a pending request on the conversation. A reply using `Root cause:`, `Corrective action:`, and `Recovery:` supplies those values. Closure stores operator confirmation rather than telemetry verification.
- Recovery reported without closure updates the saved outcome. A new observation, follow-up, or attached log can resume the linked investigation. Reanalysis retains the conversation and previous structured investigation records.
- The Resolution Crew plans candidate causes and checks, executes scoped CrewAI tools in bounded parallel workers, and evaluates the recorded results. Candidate comparisons stay in SQLite. The standard PDF presents only operational findings.

```mermaid
flowchart TD
    Message --> Router{Explicit operation?}
    Router -->|Yes| Validation[Validate linked records and transition]
    Validation -->|Missing facts| Clarification[Request closure details]
    Clarification --> Message
    Validation -->|Complete| SQLite[Persist operation and operator outcome]
    Router -->|Support question| RAG[Rank relevant passages]
    RAG --> Crew[IT Support Crew]
    Router -->|New technical evidence| Flow[Resume incident Flow]
    Flow --> Checks[Run checks against stored evidence]
    Checks --> Recommendation[Compare candidate solutions]
```

## Request routing

```mermaid
flowchart TD
  Chat[User message] --> Route[Python intent router]
  Route -->|Greeting or status| Direct[Direct response]
  Route -->|Question| Support[IT Support Crew]
  Support --> Sources[Scoped FAISS passages]
  Route -->|Problem report| Flow[Investigation Flow]
  Route -->|Create ticket| Queue[Persist and enqueue]
  Form[Ticket form] --> Queue
  Queue --> Triage[Ticket Management Crew]
  Triage -->|Technical work needed| Flow
  Flow --> Plan[Resolution Crew plans candidates and checks]
  Plan --> Checks[Scoped read-only diagnostic tools]
  Checks --> Evaluate[Resolution Crew compares options]
  Evaluate --> Action[Recommendation, request for information, or escalation]
  Action --> Verify[Operator approval and verification]
```

1. **Simple IT question.** The router chooses a single support task with bounded conversation context and relevant source excerpts. Status lookup and greeting are served directly. Citation IDs must match retrieved sources.
2. **Complex VPN issue.** The Flow retrieves evidence once. The Resolution Agent proposes a bounded candidate set and selects up to four checks. Python runs the checks, verifies evidence IDs and removes unsupported candidates from the comparison context. The second task weighs viable options and recommends a next action. SQLite stores the structured results and concise decisions.
3. **New ticket.** Chat and the ticket form persist first. A single SQLite worker claims ready work by priority, with aging for older jobs. Transient provider failures can retry. Interrupted running jobs are requeued on startup.
4. **Provider failure.** HTTP failure types stay distinct. A configured fallback is tried for transient errors within the same deadline. A failed ticket remains available for reanalysis. API keys and raw prompts are excluded from the workbench's diagnostic log.
5. **Failed solution.** Recovery records the outcome. The operator can request an alternative using stored context, attach fresh evidence, or escalate. The verification tool only exposes synthetic recovery telemetry after a matching approved action.

Set `CREWAI_DEBUG=true` to log operation durations, selected provider and model, diagnostic outcomes, and provider token counts when supplied. The UI reads persisted progress through SSE and displays validated responses once complete. Provider token deltas are not rendered.

