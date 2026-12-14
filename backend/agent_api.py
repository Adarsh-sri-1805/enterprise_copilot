import asyncio
import json
import os
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel
from sqlalchemy import func, select

from backend import live
from backend.agent_db import AgentRun, Stage
from backend.agent_runtime import (RunError, ensure_run, public_run, queue, saved_outputs, submit)
from backend.db import (
    Activity, Asset, Conversation, Diagnostic, Hypothesis,
    Incident, Investigation, Message, Resolution, Session,
    now, serialize
)
from backend.demo import ALL_CASES, BASE, asset_id, seed
from backend.sample_knowledge import seed_support_samples
from backend.report import build_pdf
from backend.support import intent
from backend.operations import execute as execute_operation, parse_operation, targets
from backend.schemas import Text

router = APIRouter(prefix="/api")


class Launch(BaseModel):
    body: Text | None = None
    incident_id: int | None = None
    asset_id: str | None = None
    demo: int | None = None


class Command(BaseModel):
    action: Literal["investigate", "question", "answer", "retry", "alternative", "approve",
                    "manual_complete", "reject", "verify", "confirm_recovery", "escalate", "cancel"]
    body: Text | None = None
    asset_id: str | None = None
    proposal_id: int | None = None
    # How an "answer" replies to a clarification question: typed text (default), a selected option, or
    # "I don't know" / skip. Optional and ignored by every other action.
    reply: Literal["text", "option", "unknown", "skip"] | None = None


def problem(message, status=409):
    raise HTTPException(status, message)


def agent_state(db, conversation_id):
    row = db.scalar(select(AgentRun).where(AgentRun.conversation_id == conversation_id))
    return public_run(db, row)


def incident_runs(db, id, include_internal=False):
    output = []
    for row in db.execute(select(AgentRun).join(Investigation).where(Investigation.incident_id == id)
                          .order_by(AgentRun.id.desc())).scalars():
        if not include_internal:
            output.append(public_run(db,row))
            continue
        stages = db.scalars(select(Stage).where(Stage.investigation_id == row.id).order_by(Stage.id)).all()
        output.append({**public_run(db, row), "stages": [stage.data() for stage in stages],
                       "hypotheses": saved_outputs(db, row.id, Hypothesis),
                       "diagnostics": saved_outputs(db, row.id, Diagnostic),
                       "resolutions": saved_outputs(db, row.id, Resolution)})
    return output


@router.get("/demo/scenarios")
def demos():
    return [{"id": index + 1, "title": title, "description": description, "asset_id": asset_id(index)}
            for index, (title, description, _) in enumerate(ALL_CASES)]



def trusted_origin(origin, request):
    """Browser origins allowed to send operator commands: local development and the frontend origins configured
    in CORS_ORIGINS / CORS_ORIGIN_REGEX. Trust never comes from the Host header, which DNS rebinding controls; for
    single-container hosting, list the public URL in CORS_ORIGINS."""
    import re
    from urllib.parse import urlsplit

    origin = origin.rstrip("/")
    if urlsplit(origin).hostname in ("127.0.0.1", "localhost", "::1"):
        return True
    configured = [item.strip().rstrip("/") for item in os.getenv("CORS_ORIGINS", "").split(",") if item.strip()]
    if origin in configured:
        return True
    pattern = os.getenv("CORS_ORIGIN_REGEX", "").strip()
    return bool(pattern and re.fullmatch(pattern, origin))


def local_operator(request: Request):
    # Blocks other websites from triggering investigations or approvals in a signed-in browser.
    origin = request.headers.get("origin")
    if origin and not trusted_origin(origin, request):
        raise HTTPException(403, "This site is not allowed to send operator commands. "
                                 "Add its URL to CORS_ORIGINS on the backend.")


def continuation_conversation(db, operation, context_id):
    target, _ = targets(db,operation,context_id)
    candidate = db.scalar(select(AgentRun).join(Investigation).where(
        Investigation.incident_id == target.id
    ).order_by(AgentRun.id.desc()).limit(1))
    if candidate is None:
        raise HTTPException(404,"No existing investigation was found for this incident.")
    if db.get(Investigation,candidate.id).state=="resolved":
        raise HTTPException(409,"Reopen the resolved ticket before resuming its investigation.")
    return db.get(Conversation,candidate.conversation_id)


def route_message(db, row, conversation, incident, body, mode):
    from backend.db import Ticket
    from backend.ticket_jobs import enqueue, wake
    import re
    import time
    from backend.provider import metric

    started = time.monotonic()
    metric("routing", started, route=mode)
    operation = parse_operation(body or "", row.data_state.get("pending_operation")) if mode in ("question","investigate","status","operational") else None
    if operation and operation.action == "continue":
        return queue(db,row,"investigate")
    if operation:
        response = execute_operation(db,operation,incident.id,row)
    elif mode == "greeting":
        response = "Hello. Ask an IT question, describe an issue, or ask me to create a support ticket."
    elif mode == "status":
        match = re.search(r"\bTKT[- ]?(\d+)\b", body or "", re.I)
        ticket = db.get(Ticket,int(match[1])) if match else db.scalar(
            select(Ticket).where(Ticket.incident_id==incident.id).order_by(Ticket.id.desc()).limit(1))
        response = f"Ticket TKT-{ticket.id:04d} is **{ticket.status}**. Assigned team: {ticket.team}." if ticket else "Enter the ticket ID, such as TKT-0001."
    elif mode == "ticket":
        issue = (body or incident.description).strip()
        if incident.category == "Conversation":
            incident.category = "IT Support"
            incident.title = issue[:120]
            incident.description = issue
        ticket = db.scalar(select(Ticket).where(Ticket.incident_id==incident.id, Ticket.description==issue))
        if ticket is None:
            ticket = Ticket(incident_id=incident.id,description=issue,severity=incident.severity,status="Open",team="Service Desk",summary="")
            db.add(ticket)
            enqueue(db,ticket)
            wake.set()
        response = f"Saved [TKT-{ticket.id:04d}](#tickets?id={ticket.id}). You can follow its analysis on the Tickets page."
    else:
        return queue(db,row,mode)
    db.add(Message(conversation_id=conversation.id,role="assistant",body=response))
    return None
@router.post("/copilot/launch", status_code=201, dependencies=[Depends(local_operator)])
def launch(request: Launch):
    from datetime import timedelta

    try:
        with Session.begin() as db:
            serialize(db)
            if request.demo is not None:
                index = request.demo - 1
                if not 0 <= index < len(ALL_CASES):
                    problem("Demo scenario not found.", 404)
                seed(db)
                seed_support_samples(db)
                title, description, _ = ALL_CASES[index]
                incident = Incident(title=f"[Synthetic] {title}", description=description,
                                    asset_id=asset_id(index), category="VPN", severity="Medium", status="Open",
                                    occurred=(BASE + timedelta(days=index, minutes=20)).isoformat(), synthetic=True)
                db.add(incident)
                db.flush()
            elif request.incident_id:
                incident = db.get(Incident, request.incident_id)
                if not incident:
                    problem("Incident not found.", 404)
            elif request.body and (operation := parse_operation(request.body)) and (operation.ticket is not None or operation.incident is not None):
                incident, _ = targets(db,operation,None)
            elif request.body:
                topic = intent(request.body)
                initial_title = "Reported from Copilot" if topic in ("investigate","ticket") else request.body[:90]
                incident = Incident(title=initial_title, description=request.body,
                                    category="Unclassified" if topic in ("investigate","ticket") else "Conversation", severity="Medium", status="Open", asset_id=None)
                db.add(incident)
                db.flush()
            else:
                problem("Enter a report, choose an incident, or select a demo.", 422)
            if request.asset_id:
                if not db.get(Asset, request.asset_id) or request.demo is not None:
                    problem("Select a valid device for this report.", 422)
                incident.asset_id = request.asset_id
            operation = parse_operation(request.body or "")
            if operation and operation.action=="continue":
                conversation = continuation_conversation(db,operation,incident.id)
                incident = db.get(Incident,conversation.incident_id)
            else:
                conversation = Conversation(title=incident.title, incident_id=incident.id)
                db.add(conversation)
                db.flush()
            row = ensure_run(db, conversation)
            body = request.body or incident.description
            db.add(Message(conversation_id=conversation.id, role="operator", body=body))
            db.add(Activity(incident_id=incident.id, event="Copilot investigation opened"))
            result = conversation.data()
            try:
                mode = intent(body) if request.body and not request.demo else "investigate"
                operation = parse_operation(body) if not request.demo else None
                if operation:
                    mode = "investigate" if operation.action == "continue" else "operational"
                cfg = route_message(db, row, conversation, incident, body, mode)
            except RunError as exc:
                cfg = None
                row.data_state = {**row.data_state, "error": str(exc), "retry_mode": mode}
            id = row.id
    except RunError as exc:
        problem(str(exc))
    if cfg:
        submit(id, mode, cfg)
    return result


@router.post("/conversations/{id}/commands", dependencies=[Depends(local_operator)])
def command(id: int, request: Command):
    action = request.action
    mode = None
    try:
        with Session.begin() as db:
            serialize(db)
            conversation = db.get(Conversation, id)
            if not conversation:
                problem("Conversation not found.", 404)
            routed_operation = parse_operation(request.body or "") if action in ("question","answer") else None
            if routed_operation and routed_operation.action == "continue":
                conversation = continuation_conversation(db,routed_operation,conversation.incident_id)
                id = conversation.id
            row = ensure_run(db, conversation)
            run = db.get(Investigation, row.id)
            incident = db.get(Incident, run.incident_id)
            if action == "cancel":
                if row.busy:
                    row.cancel = True
                return public_run(db, row)
            if row.busy:
                problem("Wait for the active investigation or cancel it before continuing.")
            state = row.data_state
            proposal = state.get("proposal") or {}
            approved = state.get("approval")
            if action in ("approve", "manual_complete", "reject"):
                if run.state != "awaiting_approval" or request.proposal_id != proposal.get("id"):
                    problem("This recommendation is no longer awaiting a decision.")
                if action == "approve" and not incident.synthetic:
                    problem("Simulated actions are only available on demo incidents.")
                payload = {"kind": "action", "proposal_id": proposal["id"], "action": proposal["recommendation"],
                           "confirmation": action, "timestamp": now()}
                db.add(Resolution(investigation_id=row.id, payload=payload))
                if action == "reject":
                    row.data_state = {**state, "approval": None}
                    run.state = "rejected"
                else:
                    row.data_state = {**state, "approval": {"proposal_id": proposal["id"], "timestamp": now(),
                                                           "kind": "simulated" if action == "approve" else "manual"}}
                    run.state = "awaiting_verification"
                db.add(Stage(investigation_id=row.id, agent="Operator",
                             label={"approve": "Simulated remediation approved and applied",
                                    "manual_complete": "Manual action marked complete",
                                    "reject": "Recommendation rejected"}[action],
                             detail=proposal["recommendation"]))
            elif action == "confirm_recovery":
                if (run.state not in ("awaiting_verification", "recovery_failed") or not approved
                        or approved["proposal_id"] != proposal.get("id") or not request.body):
                    problem("Complete an approved action and describe how recovery was confirmed.")
                verification = {"kind": "verification", "result": "user-confirmed", "detail": request.body,
                                "evidence_ids": [], "simulated": approved["kind"] == "simulated"}
                db.add(Resolution(investigation_id=row.id, payload=verification))
                db.add(Stage(investigation_id=row.id, agent="Operator", label="Recovery confirmed by operator",
                             detail=request.body))
                db.add(Activity(incident_id=incident.id, event="Incident resolved by explicit operator confirmation"))
                row.data_state = {**state, "verification": verification}
                run.state, incident.status = "resolved", "Resolved"
            elif action == "verify":
                if run.state not in ("awaiting_verification", "recovery_failed") or not approved:
                    problem("Approve or confirm completion of the recommended action first.")
                mode = "verify"
            elif action == "escalate":
                if run.state == "resolved":
                    problem("A resolved investigation cannot be escalated.")
                mode = "escalate"
            elif action == "alternative":
                if not proposal or run.state not in ("rejected", "recovery_failed", "awaiting_approval"):
                    problem("An alternative requires a prior recommendation.")
                mode = "alternative"
            elif action == "retry":
                if run.state not in ("error", "interrupted", "cancelled", "ready") and not state.get("error"):
                    problem("There is no failed or interrupted operation to retry.")
                mode = state.get("retry_mode") or "investigate"
            else:
                import re
                from backend.ticket_draft import REPLY_TEXT

                reply = request.reply or "text"
                clarification = state.get("clarification") or {}
                pending = clarification.get("pending") if action == "answer" else None
                if pending and reply in REPLY_TEXT and not request.body:
                    request.body = REPLY_TEXT[reply]
                operation = parse_operation(request.body or "", state.get("pending_operation"))
                mode = intent(request.body) if action == "question" and request.body else "investigate"
                if operation:
                    mode = "investigate" if operation.action=="continue" else "operational"
                elif request.body and incident.category != "Conversation" and re.search(
                    r"\b(logs? (?:show|report)|new evidence|diagnostic result|still (?:failing|disconnecting)|did not fix)\b", request.body, re.I
                ):
                    mode = "investigate"
                if action in ("question", "answer") and not request.body:
                    problem("Enter a message.", 422)
                if action == "answer" and run.state not in ("needs_details", "needs_logs"):
                    problem("The investigation is not waiting for a reply.")
                if pending and not operation and mode == "investigate":
                    if reply == "option" and request.body not in pending["options"]:
                        problem("Choose one of the offered answers or type your own.", 422)
                    # The reply is processed by the worker; the busy flag prevents a second reply meanwhile.
                    mode = "clarify"
                    row.data_state = {**state, "clarification": {**clarification, "reply": {
                        "kind": reply, "body": request.body[:4000], "field": pending["field"]}}}
                if request.asset_id:
                    if incident.synthetic or not db.get(Asset, request.asset_id):
                        problem("Select a valid device for this incident.", 422)
                    incident.asset_id = request.asset_id
                if request.body:
                    db.add(Message(conversation_id=id, role="operator", body=request.body))
                if mode == "investigate" and run.state == "resolved":
                    problem("Finish verification before starting a new investigation on this conversation.")
            cfg = route_message(db, row, conversation, incident, request.body, mode) if mode else None
            result = {**public_run(db, row),"conversation_id":conversation.id}
        if mode and cfg:
            submit(result["id"], mode, cfg)
        return result
    except RunError as exc:
        problem(str(exc), 400)



def assistant_lifecycle(db, run_id):
    """Expose user-facing stages from the current operation only."""
    latest_queue = select(func.max(Stage.id)).where(
        Stage.investigation_id == run_id, Stage.label == "Queued"
    ).scalar_subquery()
    labels = {
        "Queued": "Request received",
        "Checking available information": "Checking available information",
        "Investigating the issue": "Investigating the issue",
        "Checking the evidence": "Checking the evidence",
        "Creating a response": "Creating a response",
        "Preparing a solution": "Preparing a solution",
        "Verifying recovery": "Verifying recovery",
        "Escalated to local support": "Creating a support ticket",
        "Drafting a support ticket": "Drafting a support ticket",
        "Updating the ticket draft": "Updating the ticket draft",
    }
    rows = db.scalars(select(Stage).where(
        Stage.investigation_id == run_id, Stage.id >= latest_queue, Stage.label.in_(labels)
    ).order_by(Stage.id))
    return [{"id": row.id, "label": labels[row.label]} for row in rows]

SSE_MAX_SECONDS = int(os.getenv("SSE_MAX_SECONDS", "900"))
SSE_REFRESH_SECONDS = float(os.getenv("SSE_REFRESH_SECONDS", "15"))
SSE_KEEPALIVE_SECONDS = float(os.getenv("SSE_KEEPALIVE_SECONDS", "12"))
SSE_TICK_SECONDS = float(os.getenv("SSE_TICK_SECONDS", "1"))


def conversation_exists(id):
    with Session() as db:
        return db.get(Conversation, id) is not None


def snapshot(id):
    with Session() as db:
        status = agent_state(db, id)
        stages = [] if not status else db.scalars(
            select(Stage).where(Stage.investigation_id == status["id"]).order_by(Stage.id.desc()).limit(60)
        ).all()
        return {"run": status, "stages": [row.data() for row in reversed(stages)]}


async def event_stream(id, request, max_seconds=None):
    """Live investigation updates.

    Every (re)connection starts with the full current snapshot, so a client that reconnects after a network drop
    or after the stream's maximum lifetime catches up without gaps. The database is queried only when this
    process records a change (live.version) or every SSE_REFRESH_SECONDS as a safety net.
    """
    from starlette.concurrency import run_in_threadpool

    loop = asyncio.get_running_loop()
    started = last_poll = last_sent = loop.time()
    limit = SSE_MAX_SECONDS if max_seconds is None else max_seconds
    previous, seen = None, None
    yield "retry: 3000\n\n"
    while not await request.is_disconnected():
        current = loop.time()
        if current - started >= limit:
            break
        version = live.version()
        if previous is None or version != seen or current - last_poll >= SSE_REFRESH_SECONDS:
            seen, last_poll = version, current
            content = json.dumps(await run_in_threadpool(snapshot, id))
            if content != previous:
                yield f"data: {content}\n\n"
                previous, last_sent = content, current
        if current - last_sent >= SSE_KEEPALIVE_SECONDS:
            yield ": keepalive\n\n"
            last_sent = current
        await asyncio.sleep(SSE_TICK_SECONDS)



@router.get("/conversations/{id}/events")
async def events(id: int, request: Request):
    from starlette.concurrency import run_in_threadpool

    if not await run_in_threadpool(conversation_exists, id):
        problem("Conversation not found.", 404)

    return StreamingResponse(
        event_stream(id, request),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no"
        }
    )


@router.get("/incidents/{id}/report")
def report(id: int):
    with Session() as db:
        incident = db.get(Incident, id)
        if not incident:
            problem("Incident not found.", 404)
        data = build_pdf(db, incident, incident_runs(db, id, include_internal=True))
    return Response(data, media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="INC-{id:04d}-report.pdf"'})

