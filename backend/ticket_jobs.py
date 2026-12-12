"""Persistent single-worker ticket queue with priority aging."""
import logging
import traceback
import threading
import time
from datetime import datetime

from pydantic import BaseModel, Field
from sqlalchemy import JSON, ForeignKey, select
from sqlalchemy.orm import Mapped, mapped_column

from backend.agent_db import AgentRun
from backend.agent_runtime import ensure_run, immediate, queue, worker
from backend.config import settings
from backend.crew_tasks import TICKET, reason
from backend.db import Base, Conversation, Incident, Investigation, Message, Session, Ticket, now
from backend.provider import ProviderError, configured_targets, crewai_llm

PRIORITY = {"Critical":1, "High":2, "Medium":3, "Low":4}
wake = threading.Event()


class TicketJob(Base):
    __tablename__ = "ticket_jobs"
    id: Mapped[int] = mapped_column(ForeignKey("tickets.id", ondelete="CASCADE"), primary_key=True)
    state: Mapped[str] = mapped_column(default="queued", index=True)
    priority: Mapped[int]
    override: Mapped[int | None]
    attempts: Mapped[int] = mapped_column(default=0)
    available: Mapped[float] = mapped_column(default=time.time)
    updated: Mapped[str] = mapped_column(default=now)
    result: Mapped[dict] = mapped_column(JSON, default=dict)


class Assessment(BaseModel):
    title: str = Field(default="",max_length=100)
    recommended_team: str = ""
    category: str
    priority: int = Field(ge=1, le=4)
    summary: str
    next_action: str
    missing_information: list[str]
    requires_investigation: bool


def enqueue(db, ticket, override=None):
    db.flush()
    job = db.get(TicketJob, ticket.id)
    if job and job.state == "running":
        raise ValueError("Analysis is already running.")
    floor = min(PRIORITY[ticket.severity], PRIORITY[db.get(Incident, ticket.incident_id).severity])
    if job is None:
        job = TicketJob(id=ticket.id, priority=floor)
        db.add(job)
    if override is not None:
        if not 1 <= override <= 4 or (floor == 1 and override != 1):
            raise ValueError("Choose priority P1–P4. Critical incidents must remain P1.")
        job.override = override
    if job.override and floor == 1:
        job.override = 1
    job.priority = job.override or floor
    job.state, job.attempts, job.available, job.updated = "queued", 0, time.time(), now()
    return job


def detail(ticket, job, db=None):
    result = dict(job.result or {}) if job else {}
    if db is not None and result.get("investigation_id"):
        agent = db.get(AgentRun,result["investigation_id"])
        investigation = db.get(Investigation,result["investigation_id"])
        if agent and investigation:
            result.update(conversation_id=agent.conversation_id, investigation_state=investigation.state,
                          question=agent.data_state.get("question") if investigation.state in ("needs_details","needs_logs") else None,
                          recommendation=(agent.data_state.get("proposal") or {}).get("recommendation"))
    short = " ".join(ticket.description.split())
    if len(short)>76:
        short = short[:76].rsplit(" ",1)[0]+"?"
    return {**ticket.data(), "title": ticket.title or ((job.result or {}).get("title") if job else None) or short, "priority":job.priority if job else PRIORITY[ticket.severity],
            "analysis_state":job.state if job else "unprocessed", "analysis":result,
            "priority_override":job.override if job else None, "updated":job.updated if job else ticket.created}


def claim():
    with Session.begin() as db:
        immediate(db)
        jobs = db.scalars(select(TicketJob).where(TicketJob.state=="queued", TicketJob.available<=time.time())).all()
        if not jobs:
            return None
        def order(job):
            age = time.time()-datetime.fromisoformat(job.updated).timestamp()
            return max(1, job.priority-int(age//300)), job.updated, job.id
        job = min(jobs, key=order)
        job.state = "running"
        job.attempts += 1
        return job.id


def process(id):
    with Session() as db:
        ticket = db.get(Ticket,id)
        if ticket is None:
            return
        incident = db.get(Incident,ticket.incident_id)
        cfg = settings(db)
        context = {"issue":ticket.description,"severity":ticket.severity,"device":incident.asset_id,
                   "reported_context":incident.description,"category":incident.category,"status":ticket.status}
        similar = db.scalars(select(Ticket).where(Ticket.incident_id==ticket.incident_id, Ticket.id!=id)
                             .order_by(Ticket.id.desc()).limit(5)).all()
        duplicate = next((row.id for row in similar if row.description.strip().casefold()==ticket.description.strip().casefold()),None)
    targets = configured_targets(cfg)
    if not targets:
        raise ProviderError("configuration","Configure an AI provider, then reanalyze the saved ticket.")
    llm = crewai_llm(cfg["provider"],cfg["model"],targets=targets, deadline=time.monotonic()+40)
    result = reason(llm,TICKET,"Triage this ticket. Prioritize availability, known business impact, urgency, "
                    "workarounds and severity. Never invent affected users or impacts. List missing context. Suggest a short issue title and a support team if justified.",
                    Assessment,context)
    result["possible_duplicate"] = duplicate
    result["provisional"] = bool(result["missing_information"])
    identity = None
    with Session.begin() as db:
        immediate(db)
        job, ticket = db.get(TicketJob,id), db.get(Ticket,id)
        if not job or not ticket:
            return
        incident = db.get(Incident,ticket.incident_id)
        floor = min(PRIORITY[ticket.severity],PRIORITY[incident.severity])
        job.priority = 1 if floor == 1 else job.override or min(floor,result["priority"])
        job.result = result
        if result["requires_investigation"] and not duplicate and ticket.status not in ("Closed","Resolved","Escalated"):
            existing = db.scalar(select(AgentRun).join(Investigation).where(
                Investigation.incident_id==incident.id, AgentRun.busy.is_(True)).limit(1))
            if not existing:
                run = db.scalar(select(AgentRun).join(Investigation).where(
                    Investigation.incident_id==incident.id,
                    AgentRun.data_state["origin_ticket"].as_integer()==id,
                ).order_by(AgentRun.id.desc()).limit(1))
                if run is None:
                    conversation = Conversation(incident_id=incident.id,title=f"Ticket TKT-{id:04d}")
                    db.add(conversation)
                    db.flush()
                    run = ensure_run(db,conversation)
                    db.add(Message(conversation_id=conversation.id,role="operator",body=ticket.description))
                queue(db,run,"investigate")
                run.data_state = {**run.data_state,"origin_ticket":id}
                if ticket.status == "Open":
                    ticket.status = "Investigating"
                identity = run.id
                job.result = {**result,"investigation_id":identity}
    if identity:
        worker(identity,"investigate",cfg["provider"],cfg["model"])
    with Session.begin() as db:
        job = db.get(TicketJob,id)
        if not job:
            return
        if identity:
            run = db.get(AgentRun,identity)
            if run:
                result["recommendation"] = (run.data_state.get("proposal") or {}).get("recommendation")
                result["investigation_id"] = identity
                result["conversation_id"] = run.conversation_id
                result["question"] = run.data_state.get("question")
                state = db.get(Investigation,identity).state
                result["investigation_state"] = state
                ticket = db.get(Ticket,id)
                if ticket and ticket.status == "Investigating":
                    ticket.status = {"needs_details":"Awaiting Information","needs_logs":"Awaiting Information",
                                     "awaiting_approval":"Awaiting Action"}.get(state,ticket.status)
                result["investigation_error"] = run.data_state.get("error")
                if run.data_state.get("error"):
                    result["error"] = run.data_state["error"]
        job.state,job.updated,job.result = ("failed" if result.get("error") else "complete"),now(),result


def loop(stop):
    with Session.begin() as db:
        for job in db.scalars(select(TicketJob).where(TicketJob.state=="running")):
            job.state = "queued"
    while not stop.is_set():
        id = claim()
        if id is None:
            wake.wait(2)
            wake.clear()
            continue
        try:
            process(id)
        except Exception as exc:
            frame = traceback.extract_tb(exc.__traceback__)[-1]
            logging.getLogger(__name__).warning("Ticket %s analysis failed (%s at %s:%s)", id, type(exc).__name__, frame.name, frame.lineno)
            with Session.begin() as db:
                job = db.get(TicketJob,id)
                if job:
                    retry = isinstance(exc,ProviderError) and exc.transient and job.attempts<3
                    job.state = "queued" if retry else "failed"
                    job.available = time.time()+max(8*job.attempts,getattr(exc,"retry_after",0))
                    job.updated = now()
                    job.result = {**job.result,"error":str(exc) if isinstance(exc,ProviderError)
                                  else "Analysis failed. Check the provider and reanalyze the ticket."}

