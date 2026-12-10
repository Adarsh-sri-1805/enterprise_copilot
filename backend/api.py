import csv
import logging
import os
from contextlib import asynccontextmanager
from datetime import timezone
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, FastAPI, Form, HTTPException, Query, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy import func, not_, or_, select
from sqlalchemy.exc import IntegrityError

from backend.agent_api import agent_state, incident_runs, router as agent_router
from backend.agent_db import AgentRun, Escalation
from backend.agent_runtime import interrupt_pending
from backend.agent_telemetry import held_recovery_file
from backend.config import EMBEDDING_MODEL, api_key, settings
from backend.db import (Activity, Asset, Base, Conversation, Diagnostic, Document, Evidence, Hypothesis, Incident,
                        Investigation, LogEvent, LogFile, Message, Resolution, Session, Setting, Ticket, engine)
from backend.demo import seed
from backend.logs import parse, store, summarize
from backend.provider import test_connection
from backend.retrieval import add_document, extract, indexed, rebuild, search, write_chunks
from backend.schemas import AppSettings, ConversationInput, IncidentInput, MessageInput, TicketInput
from backend.workflow import collect

logger=logging.getLogger(__name__)


def index_current():
    try:
        with Session() as db:
            rebuild(db)
    except Exception:
        logger.warning("Initial or background indexing unavailable. Retry reindexing from Knowledge Base.")


@asynccontextmanager
async def lifespan(app):
    from threading import Thread

    Base.metadata.create_all(engine)
    with Session.begin() as db:
        seed(db)
    interrupt_pending()
    Thread(target=index_current,daemon=True).start()
    yield


app=FastAPI(title="Enterprise IT Incident Intelligence",lifespan=lifespan)
router=APIRouter(prefix="/api")

@app.exception_handler(RequestValidationError)
async def validation_error(request, exc):
    detail=[{"loc":error["loc"],"msg":error["msg"],"type":error["type"]} for error in exc.errors()]
    return JSONResponse(status_code=422,content={"detail":detail})




def session():
    with Session() as db:
        try:
            yield db
        except IntegrityError:
            db.rollback()
            raise HTTPException(409,"The record conflicts with existing data.") from None


DB=Annotated[Session,Depends(session)]


def get(db,model,id):
    value=db.get(model,id)
    if value is None:
        raise HTTPException(404,f"{model.__name__} not found.")
    return value


def records(db,statement):
    return [row.data() for row in db.scalars(statement)]


def activity(db,message,incident_id=None):
    db.add(Activity(event=message,incident_id=incident_id))


def upload_bytes(file):
    data=file.file.read(5_000_001)
    if not data or len(data)>5_000_000:
        raise HTTPException(400,"Upload a nonempty file under 5 MB.")
    return data


@router.get("/health")
def health():
    return {"status":"ok"}


@router.get("/dashboard")
def dashboard(db:DB):
    totals=dict(db.execute(select(Incident.status,func.count()).group_by(Incident.status)).all())
    categories=db.execute(select(Incident.category,func.count()).group_by(Incident.category)).all()
    dates=func.substr(Incident.created,1,10)
    trends=db.execute(select(dates,func.count()).group_by(dates).order_by(dates.desc()).limit(30)).all()
    total=sum(totals.values())
    return {"total":total,"statuses":totals,"resolution_rate":round(100*totals.get("Resolved",0)/total,1) if total else 0,
            "categories":[{"label":key,"count":value} for key,value in categories],
            "trends":[{"label":key,"count":value} for key,value in reversed(trends)],
            "recent":records(db,select(Incident).order_by(Incident.created.desc(),Incident.id.desc()).limit(8)),
            "investigations":[{"id":run.id,"conversation_id":state.conversation_id,"state":run.state,
                               "incident_id":run.incident_id,"created":run.created}
                              for run,state in db.execute(select(Investigation,AgentRun)
                              .join(AgentRun).order_by(Investigation.id.desc()).limit(6))],
            "tickets":records(db,select(Ticket).order_by(Ticket.id.desc()).limit(6)),
            "activity":records(db,select(Activity).order_by(Activity.id.desc()).limit(8))}


@router.get("/assets")
def assets(db:DB):
    return records(db,select(Asset).order_by(Asset.id))


@router.get("/incidents")
def incidents(db:DB,q:str="",status:str="",severity:str=""):
    stmt=select(Incident).order_by(Incident.id.desc())
    if q.strip():
        needle=q.lower().strip()
        stmt=stmt.where(func.instr(func.lower(Incident.title+" "+Incident.description+" "+Incident.category),needle)>0)
    if status:
        stmt=stmt.where(Incident.status==status)
    if severity:
        stmt=stmt.where(Incident.severity==severity)
    return records(db,stmt)


def write_incident(db,payload,item=None):
    if payload.asset_id:
        get(db,Asset,payload.asset_id)
    values=payload.model_dump()
    values["occurred"]=payload.occurred.astimezone(timezone.utc).isoformat() if payload.occurred else None
    previous=item.status if item else None
    if item and previous != "Resolved" and payload.status == "Resolved":
        agent_run = db.scalar(select(AgentRun.id).join(Investigation)
                             .where(Investigation.incident_id == item.id).limit(1))
        if agent_run:
            raise HTTPException(409, "Verify recovery or record operator confirmation in the Copilot conversation.")
    if item is None:
        item=Incident(**values)
        db.add(item)
        db.flush()
    else:
        for key,value in values.items():
            setattr(item,key,value)
    change="Incident created" if previous is None else f"Status changed from {previous} to {item.status}" if previous!=item.status else "Incident edited"
    activity(db,change,item.id)
    db.commit()
    return item.data()


@router.post("/incidents",status_code=201)
def create_incident(payload:IncidentInput,db:DB):
    return write_incident(db,payload)


@router.get("/incidents/{id}")
def incident(id:int,db:DB):
    item=get(db,Incident,id)
    asset=db.get(Asset,item.asset_id) if item.asset_id else None
    linked = LogFile.incident_id==id
    if item.synthetic and item.asset_id:
        linked = or_(linked, LogFile.synthetic.is_(True) &
                     (LogFile.name == f"Synthetic {item.asset_id} · before resolution"))
    return {**item.data(),"investigations":incident_runs(db,id),"asset":asset.data() if asset else None,
            "history":records(db,select(Activity).where(Activity.incident_id==id).order_by(Activity.id.desc())),
            "evidence":records(db,select(Evidence).where(Evidence.incident_id==id).order_by(Evidence.timestamp.desc())),
            "logs":records(db,select(LogFile).where(linked,not_(held_recovery_file())).order_by(LogFile.id.desc()))}


@router.put("/incidents/{id}")
def edit_incident(id:int,payload:IncidentInput,db:DB):
    return write_incident(db,payload,get(db,Incident,id))


@router.delete("/incidents/{id}")
def delete_incident(id:int,db:DB):
    item=get(db,Incident,id)
    db.delete(item)
    activity(db,f"Deleted INC-{id:04d}")
    db.commit()
    return {"deleted":id}


@router.get("/conversations")
def conversations(db:DB):
    return records(db,select(Conversation).order_by(Conversation.id.desc()))


@router.post("/conversations",status_code=201)
def create_conversation(payload:ConversationInput,db:DB):
    get(db,Incident,payload.incident_id)
    row=Conversation(**payload.model_dump())
    db.add(row)
    activity(db,"Conversation opened",payload.incident_id)
    db.commit()
    return row.data()


@router.get("/conversations/{id}")
def conversation(id:int,db:DB):
    item=get(db,Conversation,id)
    incident_id=item.incident_id
    runs=records(db,select(Investigation).where(Investigation.incident_id==incident_id).order_by(Investigation.id.desc()))
    run_ids=[run["id"] for run in runs]
    return {**item.data(),"run":agent_state(db,id),"context":incident(incident_id,db),
            "messages":records(db,select(Message).where(Message.conversation_id==id).order_by(Message.id)),
            "timeline":runs,
            "hypotheses":records(db,select(Hypothesis).where(Hypothesis.investigation_id.in_(run_ids))),
            "diagnostics":records(db,select(Diagnostic).where(Diagnostic.investigation_id.in_(run_ids))),
            "resolutions":records(db,select(Resolution).where(Resolution.investigation_id.in_(run_ids)))}


@router.post("/conversations/{id}/messages",status_code=201)
def add_message(id:int,payload:MessageInput,db:DB):
    item=get(db,Conversation,id)
    message=Message(conversation_id=id,role="operator",body=payload.body)
    db.add(message)
    activity(db,"Operator note recorded",item.incident_id)
    db.commit()
    return message.data()


@router.get("/investigations/{id}/progress")
def progress(id:int,db:DB):
    return get(db,Investigation,id).data()


@router.post("/incidents/{id}/evidence")
def collect_evidence(id:int,db:DB):
    item=get(db,Incident,id)
    warnings=collect(db,item)
    activity(db,"Evidence collected",id)
    db.commit()
    return {"warnings":warnings,"incident":incident(id,db)}


@router.get("/documents")
def documents(db:DB):
    state="Indexed" if indexed(db) else "Pending"
    return [{**row,"index_status":state} for row in records(db,select(Document).order_by(Document.id))]


@router.get("/documents/{id}")
def document(id:int,db:DB):
    row=get(db,Document,id)
    return {**row.data(),"sections":row.sections}


@router.post("/documents",status_code=201)
def upload_document(file:UploadFile,db:DB,background:BackgroundTasks,category:Annotated[str,Form(max_length=80)]="VPN"):
    name=Path(file.filename or "upload").name
    try:
        row=add_document(db,name,category.strip() or "VPN",extract(name,upload_bytes(file)))
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(400,str(exc)) from None
    except Exception:
        raise HTTPException(400,"Could not extract document text. Verify the file format.") from None
    activity(db,"Knowledge document uploaded")
    db.commit()
    background.add_task(index_current)
    return row.data()


@router.delete("/documents/{id}")
def remove_document(id:int,db:DB,background:BackgroundTasks):
    db.delete(get(db,Document,id))
    activity(db,"Knowledge document deleted")
    db.commit()
    background.add_task(index_current)
    return {"deleted":id}


@router.post("/knowledge/reindex")
def reindex(db:DB):
    for row in db.scalars(select(Document)):
        write_chunks(db,row)
    db.commit()
    try:
        return {"entries":rebuild(db)}
    except Exception:
        raise HTTPException(503,"Embedding model unavailable. Check the model cache and retry.") from None


@router.get("/knowledge/search")
def semantic_search(db:DB,q:Annotated[str,Query(min_length=1,max_length=4000)],category:str="",top_k:Annotated[int|None,Query(ge=1,le=20)]=None):
    try:
        return search(db,q,category=category or None,top_k=top_k)
    except Exception:
        raise HTTPException(503,"Embedding model unavailable. Check the model cache and retry.") from None


@router.get("/historical/search")
def historical_search(db:DB,q:Annotated[str,Query(min_length=1,max_length=4000)],asset_id:str="",code:str=""):
    try:
        return search(db,q,kind="historical",asset_id=asset_id,codes=[code] if code else [])
    except Exception:
        raise HTTPException(503,"Historical semantic index unavailable.") from None


def visible_log(db,id):
    value = db.scalar(select(LogFile).where(LogFile.id==id, not_(held_recovery_file())))
    if value is None:
        raise HTTPException(404, "Log file not found.")
    return value


@router.get("/logs")
def logs(db:DB):
    return records(db,select(LogFile).where(not_(held_recovery_file())).order_by(LogFile.id.desc()))


@router.post("/logs",status_code=201)
def upload_log(file:UploadFile,db:DB,incident_id:Annotated[int|None,Form()]=None):
    if incident_id:
        get(db,Incident,incident_id)
    name=Path(file.filename or "upload").name
    try:
        events=parse(name,upload_bytes(file))
    except (ValueError,csv.Error,TypeError) as exc:
        raise HTTPException(400,str(exc)) from None
    row=LogFile(name=name,incident_id=incident_id)
    db.add(row)
    store(db,row,events)
    activity(db,"Logs uploaded",incident_id)
    db.commit()
    return {**row.data(),"events":len(events)}


@router.get("/logs/{id}")
def log_detail(id:int,db:DB,q:str="",asset:str="",level:str="",connection:str="",offset:Annotated[int,Query(ge=0)]=0):
    file=visible_log(db,id)
    statement=select(LogEvent).where(LogEvent.file_id==id)
    assets=list(db.scalars(select(LogEvent.asset_id).where(LogEvent.file_id==id).distinct().order_by(LogEvent.asset_id)))
    levels=list(db.scalars(select(LogEvent.level).where(LogEvent.file_id==id).distinct().order_by(LogEvent.level)))
    if q.strip():
        statement=statement.where(func.instr(func.lower(LogEvent.event+" "+LogEvent.message+" "+LogEvent.code),q.strip().lower())>0)
    for column,value in ((LogEvent.asset_id,asset),(LogEvent.level,level),(LogEvent.connection,connection)):
        if value:
            statement=statement.where(column==value)
    events=list(db.scalars(statement.order_by(LogEvent.timestamp,LogEvent.id)))
    return {"file":file.data(),"assets":assets,"levels":levels,"events":[row.data() for row in events[offset:offset+100]],
            **summarize(events)}


@router.put("/logs/{id}/association")
def associate_log(id:int,db:DB,incident_id:int|None=None):
    if incident_id:
        get(db,Incident,incident_id)
    file=visible_log(db,id)
    file.incident_id=incident_id
    activity(db,"Log attachment updated",incident_id)
    db.commit()
    return file.data()


@router.get("/tickets")
def tickets(db:DB,status:str="",severity:str=""):
    statement=select(Ticket).order_by(Ticket.id.desc())
    if status:
        statement=statement.where(Ticket.status==status)
    if severity:
        statement=statement.where(Ticket.severity==severity)
    simulated = set(db.scalars(select(Escalation.ticket_id)))
    return [{**row, "simulated": row["id"] in simulated} for row in records(db,statement)]


@router.get("/tickets/{id}")
def ticket_detail(id:int,db:DB):
    return get(db,Ticket,id).data()


def write_ticket(db,payload,ticket=None):
    link = db.get(Escalation, ticket.incident_id) if ticket else None
    if link and link.ticket_id == ticket.id and payload.incident_id != ticket.incident_id:
        raise HTTPException(409, "An escalated ticket must stay linked to its original incident.")
    get(db,Incident,payload.incident_id)
    data=payload.model_dump()
    if ticket:
        for key,value in data.items():
            setattr(ticket,key,value)
    else:
        ticket=Ticket(**data)
        db.add(ticket)
    activity(db,"Support ticket saved",payload.incident_id)
    db.commit()
    return ticket.data()


@router.post("/tickets",status_code=201)
def create_ticket(payload:TicketInput,db:DB):
    return write_ticket(db,payload)


@router.put("/tickets/{id}")
def update_ticket(id:int,payload:TicketInput,db:DB):
    return write_ticket(db,payload,get(db,Ticket,id))


@router.get("/settings")
def get_settings(db:DB):
    return {**settings(db),"configured":{name:bool(api_key(name)) for name in ("gemini","groq")},
            "embedding_model":EMBEDDING_MODEL}


@router.put("/settings")
def change_settings(payload:AppSettings,db:DB):
    if payload.api_key and payload.provider=="offline":
        raise HTTPException(400,"Select Gemini or Groq before supplying a key.")
    db.merge(Setting(id=1,values=payload.model_dump()))
    db.commit()
    if payload.api_key:
        os.environ[f"{payload.provider.upper()}_API_KEY"]=payload.api_key.strip()
    return get_settings(db)


@router.post("/settings/test")
def provider_test(payload:AppSettings):
    try:
        test_connection(payload.provider,payload.model,payload.api_key)
    except ValueError as exc:
        raise HTTPException(400,str(exc)) from None
    return {"connected":True}


@router.post("/demo/reset")
def reset_demo(db:DB,background:BackgroundTasks,confirm:bool=False):
    if not confirm:
        raise HTTPException(400,"Confirm that synthetic documents and logs will be reset.")
    seed(db,reset=True)
    db.commit()
    background.add_task(index_current)
    return {"reset":True}


app.include_router(router)
app.include_router(agent_router)

