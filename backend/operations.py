"""Validated, provider-independent commands for the local operator console."""
import re
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select

from backend.agent_db import AgentRun
from backend.db import Activity, Incident, Investigation, Resolution, Ticket, now
from backend.ticket_jobs import PRIORITY, TicketJob

ID = re.compile(r"\b(TKT|INC)[- ](\d{1,10})\b", re.I)
FIELD = re.compile(r"(?:^|[.;\n]|\b(?:record|and)\s+)\s*(root cause|corrective action|recovery(?: evidence| confirmation)?)\s*[:=]\s*", re.I)
CLOSED = {"Closed", "Resolved"}


class Operation(BaseModel):
    action: Literal["close", "reopen", "escalate", "priority", "assign", "details", "list", "note", "recovery", "continue", "incident_status"]
    ticket: int | None = None
    incident: int | None = None
    priority: int | None = None
    team: str | None = None
    notes: dict[str, str] = Field(default_factory=dict)
    status: str | None = None


def fields(body):
    hits = list(FIELD.finditer(body))
    return {{"root cause":"root_cause","corrective action":"corrective_action"}.get(m[1].lower(),"recovery"):
            body[m.end():hits[i+1].start() if i+1<len(hits) else len(body)].strip(" ;.\n")
            for i,m in enumerate(hits)}


def parse_operation(body, pending=None):
    raw = body.strip()
    text = raw.casefold()
    ids = {name.lower(): int(value) for name,value in ID.findall(raw)}
    ticket, incident = ids.get("tkt"), ids.get("inc")
    notes = fields(raw)
    command = text.split("root cause:",1)[0]
    action = None
    if re.match(r"^(?:please\s+)?(?:close|resolve|mark .+ resolved)\b", command):
        action = "close"
    elif re.match(r"^(?:please\s+)?reopen\b", command):
        action = "reopen"
    elif re.match(r"^(?:please\s+)?escalate\b", command):
        action = "escalate"
    elif ("ticket" in command or ticket is not None) and re.search(r"\b(assign|reassign)\b", command):
        action = "assign"
    elif re.search(r"\b(priority|prioritize)\b", command) and re.search(r"\b(set|update|change|prioritize|mark)\b", command):
        action = "priority"
    elif incident is not None and re.search(r"\b(set|update|change|mark)\b.*\bstatus\b", command):
        action = "incident_status"
    elif re.search(r"\b(list|show|display)\b.*\b(active|open|pending)\b.*\btickets\b", text):
        action = "list"
    elif re.match(r"^(?:please\s+)?(?:continue|resume)\b", text):
        action = "continue"
    elif ticket or incident or "investigation" in text or "ticket" in text:
        if re.search(r"\b(details|status|show|retrieve|get|what is)\b", text):
            action = "details"
    if pending and notes and not action:
        return Operation.model_validate({**pending,"notes":{**pending.get("notes",{}),**notes}})
    if not action and notes:
        action = "note"
    if not action and re.search(r"\b(working again|works now|recovery (?:is )?confirmed|issue (?:is )?(?:fixed|resolved)|no longer disconnects|fixed the issue)\b", text):
        action, notes = "recovery", {"recovery":raw}
    if not action:
        return None
    if any(len({int(number) for prefix,number in ID.findall(raw) if prefix.lower()==kind})>1
           for kind in ("tkt","inc")):
        raise HTTPException(422,"Specify only one ticket and one incident per command.")
    priority = re.search(r"\bP([1-4])\b", command, re.I)
    team = re.search(r"\bto(?: the)?\s+([^.;\n]+)", raw, re.I) if action == "assign" else None
    status = re.search(r"\b(?:to|as)\s+(open|investigating|awaiting confirmation|escalated|resolved)\b", command)
    return Operation(action=action,ticket=ticket,incident=incident,notes=notes,status=status[1].title() if status else None,
                     priority=int(priority[1]) if priority else None,team=team[1].strip() if team else None)


def link(kind, id):
    return f"[{'TKT' if kind=='tickets' else 'INC'}-{id:04d}](#{kind}?id={id})"


def targets(db, operation, context_id):
    ticket = db.get(Ticket,operation.ticket) if operation.ticket is not None else None
    if operation.ticket is not None and ticket is None:
        raise HTTPException(404,"That ticket does not exist.")
    id = operation.incident if operation.incident is not None else ticket.incident_id if ticket else context_id
    incident = db.get(Incident,id) if id is not None else None
    if incident is None or incident.category == "Conversation":
        raise HTTPException(422,"Provide an existing ticket or incident ID.")
    if ticket and ticket.incident_id != incident.id:
        raise HTTPException(409,"The specified ticket is linked to a different incident.")
    return incident,ticket


def execute(db, operation, context_id, conversation_run):
    """Run inside the caller's SQLite write transaction."""
    action = operation.action
    if action == "list":
        rows = db.scalars(select(Ticket).where(Ticket.status.not_in(CLOSED)).order_by(Ticket.id.desc()).limit(20)).all()
        return "\n".join(f"- {link('tickets',t.id)} · {t.status} · {t.team}" for t in rows) or "There are no active tickets."
    incident, ticket = targets(db,operation,context_id)
    if ticket is None and operation.incident is None and action in ("details","priority","assign","escalate","close","reopen"):
        candidates = db.scalars(select(Ticket).where(Ticket.incident_id==incident.id).limit(2)).all()
        if len(candidates)==1:
            ticket = candidates[0]
        elif len(candidates)>1:
            raise HTTPException(422,"Several tickets are linked to this incident. Specify the ticket ID.")
    states = db.execute(select(Investigation, AgentRun).outerjoin(AgentRun).where(
        Investigation.incident_id==incident.id).order_by(Investigation.id.desc())).all()
    if action == "details":
        description = f"{link('incidents',incident.id)} · {incident.title} · {incident.status}"
        if ticket:
            job = db.get(TicketJob,ticket.id)
            description += f"\n\n{link('tickets',ticket.id)} · {ticket.status} · P{job.priority if job else PRIORITY[ticket.severity]} · {ticket.team}\n\n{ticket.description}"
        if states and states[0][1]:
            description += f"\n\n[Open investigation](#copilot?id={states[0][1].conversation_id})"
        return description
    if action == "continue":
        existing = next((run for _,run in states if run),None)
        if existing and existing.id != conversation_run.id:
            return f"Continue the existing [investigation](#copilot?id={existing.conversation_id}) for {link('incidents',incident.id)}."
        raise HTTPException(409,"Use the existing investigation conversation to continue.")
    if any(run and run.busy for _,run in states):
        raise HTTPException(409,"Wait for the linked investigation to finish before changing its records.")
    if action in ("priority","assign","escalate","reopen") and ticket is None:
        raise HTTPException(422,"Specify a ticket ID for this operation.")
    if action == "incident_status":
        if operation.status not in ("Open","Investigating","Awaiting Confirmation","Escalated") or incident.status=="Resolved":
            raise HTTPException(409,"Specify an open workflow status. Use the closure or reopening command for resolved incidents.")
        incident.status = operation.status
        db.add(Activity(incident_id=incident.id,event=f"Status set to {incident.status} by operator"))
        db.flush()
        db.refresh(incident)
        return f"{link('incidents',incident.id)} is **{incident.status}**."
    job = db.get(TicketJob,ticket.id) if ticket else None
    if job and job.state=="running":
        raise HTTPException(409,"Wait for ticket analysis to finish before changing this record.")
    if action in ("priority","assign","escalate") and ticket.status in CLOSED:
        raise HTTPException(409,"Reopen the ticket before changing this field.")
    if action == "priority":
        if operation.priority is None:
            raise HTTPException(422,"Specify a priority from P1 through P4.")
        if operation.priority != 1 and "Critical" in (ticket.severity,incident.severity):
            raise HTTPException(409,"Critical issues must remain P1.")
        if not job:
            job = TicketJob(id=ticket.id,state="unprocessed",priority=operation.priority)
            db.add(job)
        job.override = job.priority = operation.priority
    elif action == "assign":
        if not operation.team or len(operation.team)>100:
            raise HTTPException(422,"Specify the destination team name.")
        ticket.team = operation.team
    elif action == "escalate":
        ticket.status = incident.status = "Escalated"
    elif action == "reopen":
        if ticket.status not in CLOSED:
            raise HTTPException(409,"Only a resolved or closed ticket can be reopened.")
        ticket.status = incident.status = "Open"
        for investigation, run in states:
            if investigation.state == "resolved":
                investigation.state = "ready"
                if run:
                    run.data_state = {**run.data_state,"proposal":None,"approval":None,"verification":None}
    elif action in ("note","recovery","close"):
        investigation = states[0][0] if states else Investigation(incident_id=incident.id,state="ready")
        if not states:
            db.add(investigation)
            db.flush()
        previous = {}
        for record in db.scalars(select(Resolution).join(Investigation).where(
            Investigation.incident_id==incident.id,
            Resolution.payload["kind"].as_string().in_(["operator_notes","operator_closure"])).order_by(Resolution.id)):
            previous.update({k:v for k,v in record.payload.items() if k in ("root_cause","corrective_action","recovery") and v})
        notes = {**previous,**{k:v for k,v in operation.notes.items() if v}}
        if action == "close":
            missing = [name for name in ("root_cause","corrective_action","recovery") if not notes.get(name)]
            if missing:
                conversation_run.data_state = {**conversation_run.data_state,"pending_operation":operation.model_dump()}
                return ("To close the records, provide " + ", ".join(k.replace("_"," ") for k in missing) +
                        ". Use: Root cause: …; Corrective action: …; Recovery: …")
            if incident.status != "Resolved":
                db.add(Activity(incident_id=incident.id,event="Incident resolved by explicit operator confirmation"))
            incident.status = "Resolved"
            if ticket:
                ticket.status = "Resolved"
                if job and job.state == "queued":
                    job.state = "complete"
            verification = {"result":"user-confirmed","detail":notes["recovery"],"simulated":False,"evidence_ids":[]}
            db.add(Resolution(investigation_id=investigation.id,payload={"kind":"operator_closure",**notes,"confirmed_at":now()}))
            for item, run in states:
                item.state = "resolved"
                if run:
                    run.data_state = {**run.data_state,"proposal":None,"approval":None,"verification":verification}
            investigation.state = "resolved"
            conversation_run.data_state = {**conversation_run.data_state,"pending_operation":None}
            db.flush()
            db.refresh(incident)
            if ticket:
                db.refresh(ticket)
            return (f"{link('tickets',ticket.id)} and " if ticket else "") + f"{link('incidents',incident.id)} " + (
                "are resolved." if ticket else "is resolved.") + " Root cause and corrective action were recorded. Recovery is operator-confirmed."
        if not notes:
            raise HTTPException(422,"Provide the root cause, corrective action, or recovery observation to record.")
        db.add(Resolution(investigation_id=investigation.id,payload={"kind":"operator_notes",**notes,"recorded_at":now()}))
        if notes.get("recovery"):
            for _, run in states:
                if run:
                    run.data_state = {**run.data_state,"approval":None,
                        "proposal":None,"verification":{"result":"reported","detail":notes["recovery"],"simulated":False,"evidence_ids":[]}}
            return f"Recorded reported recovery on {link('incidents',incident.id)}. To close it, ask me to resolve it and include any missing resolution details."
        return f"Recorded the operator notes on {link('incidents',incident.id)}."
    if job:
        job.updated = now()
    db.add(Activity(incident_id=incident.id,event=f"Ticket TKT-{ticket.id:04d} updated by operator"))
    db.flush()
    db.refresh(ticket)
    return f"{link('tickets',ticket.id)} · **{ticket.status}** · P{job.priority if job else PRIORITY[ticket.severity]} · {ticket.team}."

