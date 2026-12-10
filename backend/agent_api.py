import asyncio
import json
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel
from sqlalchemy import select

from backend.agent_db import AgentRun, Stage
from backend.agent_runtime import (RunError, ensure_run, immediate, public_run, queue,
                                   saved_outputs, submit)
from backend.db import (Activity, Asset, Conversation, Diagnostic, Hypothesis, Incident, Investigation,
                        Message, Resolution, Session, now)
from backend.demo import ALL_CASES, BASE, asset_id
from backend.report import build_pdf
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


def problem(message, status=409):
    raise HTTPException(status, message)


def agent_state(db, conversation_id):
    row = db.scalar(select(AgentRun).where(AgentRun.conversation_id == conversation_id))
    return public_run(db, row)


def incident_runs(db, id):
    output = []
    for row in db.execute(select(AgentRun).join(Investigation).where(Investigation.incident_id == id)
                          .order_by(AgentRun.id.desc())).scalars():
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


@router.post("/copilot/launch", status_code=201)
def launch(request: Launch):
    from datetime import timedelta

    try:
        with Session.begin() as db:
            immediate(db)
            if request.demo is not None:
                index = request.demo - 1
                if not 0 <= index < len(ALL_CASES):
                    problem("Demo scenario not found.", 404)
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
            elif request.body:
                incident = Incident(title="Reported from Copilot", description=request.body,
                                    category="Unclassified", severity="Medium", status="Open", asset_id=None)
                db.add(incident)
                db.flush()
            else:
                problem("Enter a report, choose an incident, or select a demo.", 422)
            if request.asset_id:
                if not db.get(Asset, request.asset_id) or request.demo is not None:
                    problem("Select a valid device for this report.", 422)
                incident.asset_id = request.asset_id
            conversation = Conversation(title=incident.title, incident_id=incident.id)
            db.add(conversation)
            db.flush()
            row = ensure_run(db, conversation)
            body = request.body or incident.description
            db.add(Message(conversation_id=conversation.id, role="operator", body=body))
            db.add(Activity(incident_id=incident.id, event="Copilot investigation opened"))
            result = conversation.data()
            try:
                cfg = queue(db, row, "investigate")
            except RunError as exc:
                cfg = None
                row.data_state = {**row.data_state, "error": str(exc), "retry_mode": "investigate"}
            id = row.id
    except RunError as exc:
        problem(str(exc))
    if cfg:
        submit(id, "investigate", cfg)
    return result


@router.post("/conversations/{id}/commands")
def command(id: int, request: Command):
    action = request.action
    mode = None
    try:
        with Session.begin() as db:
            immediate(db)
            conversation = db.get(Conversation, id)
            if not conversation:
                problem("Conversation not found.", 404)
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
                mode = "question" if action == "question" else "investigate"
                if action in ("question", "answer") and not request.body:
                    problem("Enter a message.", 422)
                if action == "answer" and run.state not in ("needs_details", "needs_logs"):
                    problem("The investigation is not waiting for a reply.")
                if request.asset_id:
                    if incident.synthetic or not db.get(Asset, request.asset_id):
                        problem("Select a valid device for this incident.", 422)
                    incident.asset_id = request.asset_id
                if request.body:
                    db.add(Message(conversation_id=id, role="operator", body=request.body))
                if mode == "investigate" and run.state in ("awaiting_verification", "resolved"):
                    problem("Finish verification before starting a new investigation on this conversation.")
            if mode:
                cfg = queue(db, row, mode)
            result = public_run(db, row)
        if mode:
            submit(result["id"], mode, cfg)
        return result
    except RunError as exc:
        problem(str(exc), 400)


@router.get("/conversations/{id}/events")
async def events(id: int, request: Request):
    with Session() as db:
        if not db.get(Conversation, id):
            problem("Conversation not found.", 404)

    def snapshot():
        with Session() as db:
            status = agent_state(db, id)
            stages = [] if not status else db.scalars(
                select(Stage).where(Stage.investigation_id == status["id"]).order_by(Stage.id.desc()).limit(60)
            ).all()
            return {"run": status, "stages": [row.data() for row in reversed(stages)]}

    async def stream():
        from starlette.concurrency import run_in_threadpool

        previous = None
        heartbeat = 0
        while not await request.is_disconnected():
            content = json.dumps(await run_in_threadpool(snapshot))
            if content != previous or heartbeat >= 12:
                yield f"data: {content}\n\n"
                previous, heartbeat = content, 0
            await asyncio.sleep(1)
            heartbeat += 1

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.get("/incidents/{id}/report")
def report(id: int):
    with Session() as db:
        incident = db.get(Incident, id)
        if not incident:
            problem("Incident not found.", 404)
        data = build_pdf(db, incident, incident_runs(db, id))
    return Response(data, media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="INC-{id:04d}-report.pdf"'})

