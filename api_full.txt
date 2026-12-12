import csv
from hashlib import sha256
import logging
import os
from contextlib import asynccontextmanager
from datetime import timezone
from pydantic import AwareDatetime
from pathlib import Path
from threading import Thread
from typing import Annotated

<<<<<<< HEAD
from fastapi import APIRouter, BackgroundTasks, Depends, FastAPI, Form, HTTPException, Query, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy import func, not_, or_, select, text
from sqlalchemy.exc import IntegrityError

from backend.agent_api import agent_state, incident_runs, router as agent_router
from backend.agent_db import AgentRun, Escalation
from backend.agent_runtime import immediate, interrupt_pending
from backend.agent_telemetry import held_recovery_file
from backend.config import EMBEDDING_MODEL, api_key, settings
from backend.db import (Activity, Asset, Base, Conversation, Document, Evidence, Incident,
                        Investigation, LogEvent, LogFile, Message, Session, Setting, Ticket, engine, now as now_for_ticket)
from backend.dashboard import METRICS, snapshot as dashboard_snapshot
from backend.demo import clear_demo
from backend.logs import LogUpload, parse, store, summarize
from backend.provider import ProviderError, test_connection
from backend.ticket_jobs import TicketJob, detail as job_detail, enqueue, loop, wake
from backend.retrieval import add_document, extract, indexed, install_catalog_revision, rebuild, search, write_chunks
from backend.schemas import AppSettings, ConversationInput, IncidentInput, MessageInput, TicketInput
from backend.workflow import collect
=======
from backend.observability import RequestLogMiddleware, configure_logging, init_sentry

configure_logging()
init_sentry()

from fastapi import APIRouter, BackgroundTasks, Depends, FastAPI, Form, HTTPException, Query, UploadFile  # noqa: E402
from fastapi.exceptions import RequestValidationError  # noqa: E402
from fastapi.middleware.cors import CORSMiddleware  # noqa: E402
from fastapi.responses import JSONResponse, Response  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402
from sqlalchemy import func, not_, or_, select  # noqa: E402
from sqlalchemy.exc import IntegrityError  # noqa: E402

from backend import auth  # noqa: E402
from backend.agent_api import agent_state, incident_runs, router as agent_router  # noqa: E402
from backend.agent_db import AgentRun, Escalation  # noqa: E402
from backend.agent_runtime import interrupt_pending, shutdown, supervisor  # noqa: E402
from backend.agent_telemetry import held_recovery_file  # noqa: E402
from backend.cache import get_cache  # noqa: E402
from backend.config import ROOT, api_key, settings  # noqa: E402
from backend.db import (Activity, Asset, Conversation, Diagnostic, Document, Evidence, Hypothesis, Incident,  # noqa: E402
                        Investigation, LogEvent, LogFile, Message, Resolution, Session, Setting, Ticket,
                        check_database, init_db)
from backend.demo import seed  # noqa: E402
from backend.embeddings import EmbeddingError, get_service  # noqa: E402
from backend.evidence import (EvidenceArtifact, EvidenceProvenance, content_hash, investigation_evidence,  # noqa: E402
                              store_artifact, verify_artifact)
from backend.logs import parse, store, summarize  # noqa: E402
from backend.provider import test_connection  # noqa: E402
from backend.retrieval import (DimensionMismatch, IndexStale, add_document, extract, index_status, search,  # noqa: E402
                               sync_index, write_chunks)
from backend.schemas import AppSettings, ConversationInput, IncidentInput, MessageInput, TicketInput  # noqa: E402
from backend.vector_store import VectorStoreError, get_store  # noqa: E402
from backend.workflow import collect  # noqa: E402
>>>>>>> 8abbb4f (Migrate infrastructure and prepare cloud deployment)

logger=logging.getLogger(__name__)
RETRIEVAL_ERRORS=(EmbeddingError,VectorStoreError,IndexStale)


<<<<<<< HEAD
def index_current(*, warm=False):
    try:
        with Session() as db:
            rebuild(db,warm=warm)
=======
def index_current():
    """Incremental vector sync. Never re-embeds with a different model on its own (see IndexStale)."""
    try:
        sync_index()
    except (IndexStale,DimensionMismatch) as exc:
        logger.error("Knowledge index needs a full reindex: %s",exc,extra={"event":"vector.stale"})
    except Exception as exc:
        logger.warning("Knowledge indexing unavailable (%s). Retry reindexing from the Knowledge Base.",
                       type(exc).__name__,extra={"event":"vector.sync_failed","error_type":type(exc).__name__})


def preload_agent_runtime():
    """Import CrewAI ahead of the first investigation (the import takes noticeable CPU time on small instances)."""
    try:
        import backend.agent_flow  # noqa: F401
        from crewai import Agent, Crew, Task  # noqa: F401
        from crewai.flow.flow import Flow  # noqa: F401
        logger.info("Agent runtime preloaded",extra={"event":"agent.preloaded"})
>>>>>>> 8abbb4f (Migrate infrastructure and prepare cloud deployment)
    except Exception:
        logger.warning("Agent runtime preload failed",exc_info=True)


def flag(name, default):
    return os.getenv(name,default).strip().lower() in ("1","true","yes","on")


@asynccontextmanager
async def lifespan(app):
<<<<<<< HEAD
    from threading import Event, Thread

    Base.metadata.create_all(engine)
    with engine.begin() as connection:
        install_catalog_revision(connection)
        columns = {row[1] for row in connection.exec_driver_sql("PRAGMA table_info(tickets)")}
        if "title" not in columns:
            connection.exec_driver_sql("ALTER TABLE tickets ADD COLUMN title VARCHAR")
        connection.execute(text("CREATE INDEX IF NOT EXISTS ix_event_file_time ON log_events(file_id, timestamp, id)"))
        connection.execute(text("CREATE INDEX IF NOT EXISTS ix_event_device_time ON log_events(asset_id, timestamp)"))
    interrupt_pending()
    Thread(target=index_current,kwargs={"warm":True},daemon=True).start()
    stop=Event()
    worker=Thread(target=loop,args=(stop,),daemon=True)
    worker.start()
    try:
        yield
    finally:
        stop.set()
        wake.set()
=======
    init_db()
    with Session.begin() as db:
        seed(db)
    interrupt_pending()
    supervisor.start()
    service=get_service()
    logger.info("Workbench started",extra={"event":"app.started","provider":service.config.provider,
                                            "model":service.config.model,"collection":get_store().collection})
    if flag("INDEX_ON_STARTUP","true"):
        Thread(target=index_current,daemon=True,name="index-sync").start()
    if flag("PRELOAD_AGENT_RUNTIME","false"):
        Thread(target=preload_agent_runtime,daemon=True,name="agent-preload").start()
    yield
    shutdown()
>>>>>>> 8abbb4f (Migrate infrastructure and prepare cloud deployment)


app=FastAPI(title="Enterprise IT Incident Intelligence",lifespan=lifespan)
# Middleware runs outermost-last: CORS -> request logging -> access gate -> routes.
app.add_middleware(auth.AccessGate)
app.add_middleware(RequestLogMiddleware)
CORS_ORIGINS=[origin.strip().rstrip("/") for origin in os.getenv("CORS_ORIGINS","").split(",") if origin.strip()]
CORS_REGEX=os.getenv("CORS_ORIGIN_REGEX","").strip() or None
if CORS_ORIGINS or CORS_REGEX:
    app.add_middleware(CORSMiddleware,allow_origins=CORS_ORIGINS,allow_origin_regex=CORS_REGEX,
                       allow_methods=["GET","POST","PUT","DELETE","OPTIONS"],
                       allow_headers=["Authorization","Content-Type"],
                       expose_headers=["Content-Disposition","X-Request-ID"],max_age=600)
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


def upload_bytes(file, limit=5_000_000):
    data=file.file.read(limit+1)
    if not data or len(data)>limit:
        raise HTTPException(400,f"Upload a nonempty file up to {limit/1_000_000:g} MB.")
    return data


@router.get("/health")
def health():
    """Liveness probe for Render. Does not touch external services."""
    return {"status":"ok"}


@router.get("/health/ready")
def readiness(probe:bool=False):
    """Check every dependency. probe=true also calls the embedding provider once to confirm its dimensions."""
    report={"status":"ok"}
    try:
        report["database"]={"ok":True,**check_database()}
    except Exception as exc:
        report["database"]={"ok":False,"error":type(exc).__name__}
    try:
        store=get_store()
        store.validate_connection()
        report["vector_store"]={"ok":True,"location":store.location,"collection":store.collection,
                                "exists":store.exists()}
        if report["vector_store"]["exists"]:
            report["vector_store"].update(points=store.count(),dimensions=store.vector_size())
    except Exception as exc:
        report["vector_store"]={"ok":False,"error":str(exc)[:200]}
    service=get_service()
    report["embeddings"]={"ok":True,"provider":service.config.provider,"model":service.config.model,
                          "configured_dimensions":service.config.dimensions,
                          "api_key_set":bool(service.config.api_key) or service.config.provider=="local"}
    if probe:
        try:
            report["embeddings"]["actual_dimensions"]=service.probe()
        except Exception as exc:
            report["embeddings"].update(ok=False,error=str(exc)[:200])
    cache=get_cache()
    report["cache"]={"configured":cache.configured,"ok":cache.ping() if cache.configured else None}
    with Session() as db:
        report["knowledge_index"]=index_status(db)
        cfg=settings(db)
    report["llm"]={"provider":cfg["provider"],"model":cfg["model"],"api_key_set":bool(api_key(cfg["provider"]))}
    required=(report["database"]["ok"],report["vector_store"]["ok"],report["embeddings"]["ok"])
    report["status"]="ok" if all(required) else "degraded"
    return JSONResponse(report,status_code=200 if all(required) else 503)


@router.get("/dashboard")
def dashboard(db:DB, days:Annotated[int,Query(ge=0,le=365)]=0):
    return dashboard_snapshot(db,days)


@router.get("/dashboard/records")
def dashboard_records(db:DB, metric:str, days:Annotated[int,Query(ge=0,le=365)]=0,
                      offset:Annotated[int,Query(ge=0)]=0):
    if metric not in METRICS:
        raise HTTPException(404,"Unknown dashboard metric.")
    return dashboard_snapshot(db,days,metric=metric,offset=offset)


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
    return {**item.data(),"run":agent_state(db,id),"context":incident(incident_id,db),
            "messages":records(db,select(Message).where(Message.conversation_id==id).order_by(Message.id))}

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
    try:
        state=index_status(db)
    except Exception:
        state="Unavailable"
    return [{**row,"index_status":state} for row in records(db,select(Document).order_by(Document.id))]


@router.get("/documents/{id}")
def document(id:int,db:DB):
    row=get(db,Document,id)
    return {**row.data(),"sections":row.sections}


@router.post("/documents",status_code=201)
def upload_document(file:UploadFile,db:DB,background:BackgroundTasks,category:Annotated[str,Form(max_length=80)]="VPN"):
    name=Path(file.filename or "upload").name
    data=upload_bytes(file)
    try:
<<<<<<< HEAD
        row=add_document(db,name,category.strip() or "VPN",extract(name,upload_bytes(file,max(1,min(100,int(os.getenv("KNOWLEDGE_UPLOAD_MB","30"))))*1_000_000)))
=======
        row=add_document(db,name,category.strip() or "VPN",extract(name,data))
>>>>>>> 8abbb4f (Migrate infrastructure and prepare cloud deployment)
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(400,str(exc)) from None
    except Exception:
        raise HTTPException(400,"Could not extract document text. Verify the file format.") from None
    store_artifact(db,"document_upload",name,data,file.content_type,document_id=row.id)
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
def reindex(db:DB,recreate:bool=False):
    for row in db.scalars(select(Document)):
        write_chunks(db,row)
    db.commit()
    try:
        try:
            return sync_index(recreate=recreate)
        except (IndexStale,DimensionMismatch):
            # An explicit reindex after an embedding model change re-embeds everything into a fresh collection.
            logger.warning("Embedding model changed; running a full re-embedding",extra={"event":"vector.full_reindex"})
            return sync_index(recreate=True)
    except RETRIEVAL_ERRORS as exc:
        raise HTTPException(503,f"Knowledge index unavailable: {exc}") from None


@router.get("/knowledge/search")
def semantic_search(db:DB,q:Annotated[str,Query(min_length=1,max_length=4000)],category:str="",top_k:Annotated[int|None,Query(ge=1,le=20)]=None):
    try:
        return search(db,q,category=category or None,top_k=top_k)
    except RETRIEVAL_ERRORS as exc:
        raise HTTPException(503,f"Semantic search unavailable: {exc}") from None


@router.get("/historical/search")
def historical_search(db:DB,q:Annotated[str,Query(min_length=1,max_length=4000)],asset_id:str="",code:str=""):
    try:
        return search(db,q,kind="historical",asset_id=asset_id,codes=[code] if code else [])
    except RETRIEVAL_ERRORS as exc:
        raise HTTPException(503,f"Historical semantic index unavailable: {exc}") from None


def visible_log(db,id):
    value = db.scalar(select(LogFile).where(LogFile.id==id, not_(held_recovery_file())))
    if value is None:
        raise HTTPException(404, "Log file not found.")
    return value


@router.get("/logs")
def logs(db:DB,incident_id:int|None=None):
    query=select(LogFile).where(not_(held_recovery_file()))
    if incident_id is not None:
        query=query.where(LogFile.incident_id==incident_id)
    return records(db,query.order_by(LogFile.id.desc()))


@router.post("/logs",status_code=201)
def upload_log(file:UploadFile,db:DB,incident_id:Annotated[int|None,Form()]=None):
    if incident_id:
        get(db,Incident,incident_id)
    name=Path(file.filename or "upload").name
    data=upload_bytes(file)
    try:
<<<<<<< HEAD
        contents=upload_bytes(file)
        digest=sha256(contents).hexdigest()
        scope=incident_id or 0
        entry=db.get(LogUpload,(digest,scope))
        if entry and db.get(LogFile,entry.file_id).incident_id==incident_id:
            raise HTTPException(409,"This file has already been uploaded for this incident or the unassigned log list.")
        events=parse(name,contents)
    except (ValueError,csv.Error,TypeError) as exc:
=======
        events=parse(name,data)
    except (ValueError,csv.Error,TypeError,UnicodeDecodeError) as exc:
>>>>>>> 8abbb4f (Migrate infrastructure and prepare cloud deployment)
        raise HTTPException(400,str(exc)) from None
    row=LogFile(name=name,incident_id=incident_id)
    db.add(row)
    store(db,row,events)
<<<<<<< HEAD
    db.merge(LogUpload(digest=digest,scope=scope,file_id=row.id))
=======
    # Keep the original upload so parsed events stay traceable to the exact submitted bytes.
    store_artifact(db,"log_upload",name,data,file.content_type,incident_id=incident_id,log_file_id=row.id)
>>>>>>> 8abbb4f (Migrate infrastructure and prepare cloud deployment)
    activity(db,"Logs uploaded",incident_id)
    db.commit()
    return {**row.data(),"events":len(events)}


@router.get("/logs/{id}")
def log_detail(id:int,db:DB,q:str="",asset:str="",level:str="",connection:str="",code:str="",
               since:AwareDatetime|None=None,until:AwareDatetime|None=None,
               offset:Annotated[int,Query(ge=0)]=0,limit:Annotated[int,Query(ge=1,le=100)]=30):
    file=visible_log(db,id)
    statement=select(LogEvent).where(LogEvent.file_id==id)
    assets=list(db.scalars(select(LogEvent.asset_id).where(LogEvent.file_id==id).distinct().order_by(LogEvent.asset_id)))
    levels=list(db.scalars(select(LogEvent.level).where(LogEvent.file_id==id).distinct().order_by(LogEvent.level)))
    if q.strip():
        statement=statement.where(func.instr(func.lower(LogEvent.event+" "+LogEvent.message+" "+LogEvent.code),q.strip().lower())>0)
    for column,value in ((LogEvent.asset_id,asset),(LogEvent.level,level),(LogEvent.connection,connection),(LogEvent.code,code)):
        if value:
            statement=statement.where(column==value)
    if since:
        statement=statement.where(LogEvent.timestamp>=since.astimezone(timezone.utc).isoformat())
    if until:
        statement=statement.where(LogEvent.timestamp<=until.astimezone(timezone.utc).isoformat())
    page=records(db,statement.order_by(LogEvent.timestamp.desc(),LogEvent.id.desc()).offset(offset).limit(limit))
    summary=statement.with_only_columns(LogEvent.timestamp,LogEvent.code,LogEvent.event,LogEvent.level,
                                        LogEvent.connection,LogEvent.asset_id)
    return {"file":file.data(),"assets":assets,"levels":levels,"events":page,
            **summarize(db.execute(summary).yield_per(500))}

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
def tickets(db:DB,status:str="",severity:str="",q:str="",priority:int|None=None,sort:str="recent"):
    statement=select(Ticket).order_by(Ticket.id.desc())
    if status:
        statement=statement.where(Ticket.status==status)
    if severity:
        statement=statement.where(Ticket.severity==severity)
    if q.strip():
        statement=statement.where(func.instr(func.lower(func.coalesce(Ticket.title,"")+" "+Ticket.description+" "+Ticket.team),q.strip().lower())>0)
    jobs={job.id:job for job in db.scalars(select(TicketJob))}
    output=[job_detail(row,jobs.get(row.id)) for row in db.scalars(statement)]
    if priority:
        output=[row for row in output if row["priority"]==priority]
    output.sort(key=(lambda row:(row["priority"],-row["id"])) if sort=="priority" else
                (lambda row:(row["updated"],row["id"])),reverse=sort!="priority")
    simulated = set(db.scalars(select(Escalation.ticket_id)))
    return [{**row, "simulated": row["id"] in simulated} for row in output]


@router.get("/tickets/{id}")
def ticket_detail(id:int,db:DB):
    return job_detail(get(db,Ticket,id),db.get(TicketJob,id),db)


def write_ticket(db,payload,ticket=None):
    link = db.get(Escalation, ticket.incident_id) if ticket else None
    if link and link.ticket_id == ticket.id and payload.incident_id != ticket.incident_id:
        raise HTTPException(409, "An escalated ticket must stay linked to its original incident.")
    incident=get(db,Incident,payload.incident_id) if payload.incident_id else None
    if incident is None:
        incident=Incident(title=payload.description[:120],description=payload.description,category="IT Support",
                          severity=payload.severity,status="Open",synthetic=False)
        db.add(incident)
        db.flush()
    data={**payload.model_dump(exclude={"priority_override","defer_analysis"}),"incident_id":incident.id}
    if ticket:
        if "title" not in payload.model_fields_set:
            data.pop("title",None)
        for key,value in data.items():
            setattr(ticket,key,value)
    else:
        ticket=Ticket(**data)
        db.add(ticket)
    job=db.get(TicketJob,ticket.id) if ticket.id else None
    try:
        if job is None or payload.priority_override is not None:
            job=enqueue(db,ticket,payload.priority_override)
            if payload.defer_analysis:
                job.state="unprocessed"
        else:
            job.updated=now_for_ticket()
    except ValueError as exc:
        raise HTTPException(409,str(exc)) from None
    activity(db,"Support ticket saved",incident.id)
    db.commit()
    wake.set()
    return job_detail(ticket,job)


@router.post("/tickets",status_code=201)
def create_ticket(payload:TicketInput,db:DB):
    return write_ticket(db,payload)


@router.put("/tickets/{id}")
def update_ticket(id:int,payload:TicketInput,db:DB):
    return write_ticket(db,payload,get(db,Ticket,id))


@router.get("/settings")
def get_settings(db:DB):
<<<<<<< HEAD
    return {**settings(db),"configured":{name:bool(api_key(name)) for name in ("gemini","groq","openrouter")},
            "embedding_model":EMBEDDING_MODEL,"connection_tests":db.get(Setting,2).values if db.get(Setting,2) else {}}
=======
    return {**settings(db),"configured":{name:bool(api_key(name)) for name in ("gemini","groq")},
            "embedding_model":get_service().describe()}
>>>>>>> 8abbb4f (Migrate infrastructure and prepare cloud deployment)


@router.put("/settings")
def change_settings(payload:AppSettings,db:DB):
    if payload.api_key and payload.provider=="offline":
        raise HTTPException(400,"Select a provider before supplying a key.")
    db.merge(Setting(id=1,values=payload.model_dump()))
    db.commit()
    if payload.api_key:
        os.environ[f"{payload.provider.upper()}_API_KEY"]=payload.api_key.strip()
    return get_settings(db)


@router.post("/settings/test")
def provider_test(payload:AppSettings,db:DB):
    row = db.get(Setting,2)
    values = dict(row.values) if row else {}
    failure = None
    try:
        test_connection(payload.provider,payload.model,payload.api_key)
    except ProviderError as exc:
        failure = exc
    values[payload.provider]={"model":payload.model,"connected":failure is None,"tested_at":now_for_ticket(),
                              "error_code":failure.code if failure else None}
    db.merge(Setting(id=2,values=values))
    db.commit()
    if failure:
        raise HTTPException(400,str(failure))
    return values[payload.provider]


@router.post("/tickets/{id}/reanalyze")
def reanalyze(id:int,db:DB):
    try:
        job=enqueue(db,get(db,Ticket,id))
        db.commit()
    except ValueError as exc:
        raise HTTPException(409,str(exc)) from None
    wake.set()
    return job_detail(get(db,Ticket,id),job)

@router.post("/demo/reset")
def reset_demo(db:DB,background:BackgroundTasks,confirm:bool=False):
    if not confirm:
        raise HTTPException(400,"Confirm that synthetic records will be removed.")
    immediate(db)
    demo_runs = select(AgentRun.id).join(Investigation).join(Incident).where(
        Incident.synthetic.is_(True), AgentRun.busy.is_(True))
    demo_jobs = select(TicketJob.id).join(Ticket).join(Incident).where(
        Incident.synthetic.is_(True), TicketJob.state == "running")
    if db.scalar(demo_runs.limit(1)) or db.scalar(demo_jobs.limit(1)):
        raise HTTPException(409,"Wait for active demo work to finish before clearing demo data.")
    clear_demo(db)
    db.commit()
    background.add_task(index_current)
    return {"reset":True}


@router.get("/investigations/{id}/evidence")
def evidence_trail(id:int,db:DB):
    """Evidence used by an investigation: provenance, SHA-256 integrity status and the findings citing it."""
    investigation=get(db,Investigation,id)
    return {"incident_id":investigation.incident_id,**investigation_evidence(db,id)}


@router.get("/evidence/{evidence_id}/verify")
def verify_evidence(evidence_id:str,db:DB):
    row=get(db,Evidence,evidence_id)
    current=content_hash(row.content)
    recorded=[{"investigation_id":link.investigation_id,"recorded_sha256":link.content_sha256,
               "intact":link.content_sha256==current}
              for link in db.scalars(select(EvidenceProvenance).where(EvidenceProvenance.evidence_id==evidence_id))]
    return {"evidence_id":evidence_id,"current_sha256":current,"provenance":recorded,
            "intact":all(item["intact"] for item in recorded) if recorded else None}


@router.get("/evidence/artifacts")
def artifacts(db:DB,incident_id:int|None=None):
    statement=select(EvidenceArtifact).order_by(EvidenceArtifact.id.desc())
    if incident_id:
        statement=statement.where(EvidenceArtifact.incident_id==incident_id)
    return records(db,statement)


@router.get("/evidence/artifacts/{id}/verify")
def verify_upload(id:int,db:DB):
    artifact=get(db,EvidenceArtifact,id)
    return verify_artifact(artifact,artifact.content if artifact.stored else None)


@router.get("/evidence/artifacts/{id}/download")
def download_upload(id:int,db:DB):
    artifact=get(db,EvidenceArtifact,id)
    if not artifact.stored:
        raise HTTPException(404,"Only the hash of this upload was kept.")
    safe=Path(artifact.filename).name.replace('"',"")
    return Response(artifact.content,media_type="application/octet-stream",
                    headers={"Content-Disposition":f'attachment; filename="{safe}"',"X-Content-SHA256":artifact.sha256})


app.include_router(router)
app.include_router(agent_router)
app.include_router(auth.router)

# Single-container hosting (e.g. Hugging Face Spaces): serve the built frontend from the API's origin.
# Mounted last so every /api route above takes precedence.
FRONTEND_DIST=ROOT / "frontend" / "dist"
if FRONTEND_DIST.is_dir():
    app.mount("/",StaticFiles(directory=FRONTEND_DIST,html=True),name="frontend")

