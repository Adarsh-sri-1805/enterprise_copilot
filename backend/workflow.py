import hashlib
import json
from datetime import datetime, timedelta, timezone

from sqlalchemy import not_, or_, select

from backend.agent_telemetry import held_recovery_file
from backend.db import Asset, Conversation, Evidence, Investigation, LogEvent, LogFile, Message, now
from backend.evidence import record_provenance
from backend.logs import summarize
from backend.retrieval import relevant_passages, search


def collect(db, incident, *, register=True):
    """Gather observed facts and supporting retrieval results for an investigation."""
    stamp=now()
    items=[("incident",f"INC-{incident.id:04d}",incident.data(),stamp,1.0)]
    asset=db.get(Asset,incident.asset_id) if incident.asset_id else None
    if asset:
        items.append(("asset",asset.id,asset.data(),stamp,1.0))
    explicit=LogFile.incident_id==incident.id
    if incident.asset_id and incident.occurred:
        anchor=datetime.fromisoformat(incident.occurred)
        low=(anchor-timedelta(minutes=30)).astimezone(timezone.utc).isoformat()
        high=(anchor+timedelta(minutes=15)).astimezone(timezone.utc).isoformat()
        scope=or_(explicit,(LogFile.incident_id.is_(None)) & (LogEvent.asset_id==incident.asset_id)
                  & (LogEvent.timestamp>=low) & (LogEvent.timestamp<=high))
    else:
        scope=explicit
    if incident.synthetic and incident.asset_id:
        scope = or_(scope, LogFile.synthetic.is_(True) &
                    (LogFile.name == f"Synthetic {incident.asset_id} · before resolution"))
    statement=select(LogEvent,LogFile).join(LogFile).where(scope, not_(held_recovery_file()))
    if incident.asset_id:
        statement=statement.where(LogEvent.asset_id==incident.asset_id)
    logs=db.execute(statement.order_by(LogEvent.timestamp.desc()).limit(180)).all()
    codes=sorted({e.code for e,_ in logs if e.code})
    for event,file in logs:
        if event.level in ("WARN","WARNING","ERROR","CRITICAL") or event.connection!="unknown" or event.code:
            items.append(("log",f"LOG-{file.id}/{event.id}",{"file":file.name,**event.data()},event.timestamp,1.0))
    for pattern in summarize([event for event,_ in logs])["patterns"]:
        items.append(("pattern","Correlated VPN logs",pattern,stamp,0.9))
    notes = list(db.scalars(select(Message).join(Conversation)
                          .where(Conversation.incident_id == incident.id, Message.role == "operator")
                          .order_by(Message.id.desc()).limit(5)))
    seen_notes = {" ".join(incident.description.casefold().split())}
    for note in notes:
        key = " ".join(note.body.casefold().split())
        if key not in seen_notes:
            items.append(("operator note", f"Message {note.id}", {"text": note.body}, note.created, 1.0))
            seen_notes.add(key)
    recent_notes = " ".join(note.body[:500] for note in notes)
    is_vpn = "vpn" in f"{incident.category} {incident.title} {incident.description}".casefold()
    query=f"{incident.title}. {incident.description} {' '.join(codes)} {recent_notes}"
    if asset:
        query+=f" {asset.os} VPN client {asset.client} {asset.profile}"
    warnings=[]
    try:
        for kind in ("knowledge","historical"):
            results = (relevant_passages(db,query,limit=4,vpn=is_vpn) if kind=="knowledge"
                       else search(db,query,kind=kind,asset_id=incident.asset_id,codes=codes,top_k=4))
            for result in results:
                items.append((kind,result["citation"],result,stamp,result["score"]))
    except Exception:
        warnings.append("Semantic retrieval unavailable. Collected device and log evidence is still available.")
    ids = []
    for kind,source,content,timestamp,score in items:
        key=json.dumps([incident.id,kind,source,content],sort_keys=True)
        evidence_id="EV-"+hashlib.sha256(key.encode()).hexdigest()[:20]
        ids.append(evidence_id)
        db.merge(Evidence(id=evidence_id,incident_id=incident.id,kind=kind,source=source,
                          content=content,timestamp=timestamp,relevance=score))
    if register:
        investigation=Investigation(incident_id=incident.id)
        db.add(investigation)
        db.flush()
        record_provenance(db,investigation.id,incident.id,ids,"Workbench evidence collection")
    else:
        return warnings, ids
    return warnings

