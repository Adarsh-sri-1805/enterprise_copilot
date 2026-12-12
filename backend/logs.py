import csv
import io
import json
from collections import Counter
from datetime import timezone
from pathlib import Path

from sqlalchemy import ForeignKey
from sqlalchemy.orm import Mapped, mapped_column

from backend.db import Base, LogEvent


class LogUpload(Base):
    __tablename__ = "log_upload_digests"
    digest: Mapped[str] = mapped_column(primary_key=True)
    scope: Mapped[int] = mapped_column(primary_key=True)
    file_id: Mapped[int] = mapped_column(ForeignKey("log_files.id", ondelete="CASCADE"))
from backend.schemas import LogInput

UP={"TUNNEL_UP","RECOVERY_OK","ACCESS_OK"}
DOWN={"TUNNEL_DOWN","PEER_CLOSED","LINK_LOSS","GATEWAY_UNREACHABLE","IDLE_LIMIT","USER_LOGOFF"}
PATTERNS={
    "Authentication failures":{"MFA_EXPIRED","AUTH_FAILED","CREDENTIAL_EXPIRED"},
    "DNS failures":{"DNS_TIMEOUT","DNS_FAILURE"},
    "Session timeouts":{"IDLE_LIMIT","SESSION_TIMEOUT"},
    "Network instability":{"LINK_LOSS","HEARTBEAT_MISSED"},
    "Gateway failures":{"GATEWAY_UNREACHABLE"},
    "Recovery events":{"RECOVERY_OK","TUNNEL_UP"},
}
COLUMNS=("timestamp","asset_id","level","event","code","connection","message")


def parse(name,content):
    raw=content.decode("utf-8-sig")
    suffix=Path(name).suffix.lower()
    if suffix==".csv":
        reader=csv.DictReader(io.StringIO(raw),strict=True)
        required={"timestamp","asset_id","level","event","message"}
        if not required.issubset(reader.fieldnames or []):
            raise ValueError("CSV must include timestamp, asset_id, level, event and message.")
        rows=list(reader)
    elif suffix==".json":
        rows=json.loads(raw)
        if not isinstance(rows,list):
            raise ValueError("JSON must be an array of log objects.")
    elif suffix in (".txt",".log"):
        rows=[]
        for line_no,line in enumerate(raw.splitlines(),1):
            if line.strip():
                parts=[part.strip() for part in line.split("|",6)]
                if len(parts)!=7:
                    raise ValueError(f"Line {line_no} must contain seven pipe-delimited fields.")
                rows.append(dict(zip(COLUMNS,parts)))
    else:
        raise ValueError("Upload CSV, JSON, TXT or LOG files.")
    if not 0<len(rows)<=20000:
        raise ValueError("Upload a file containing 1 to 20,000 events.")
    events=[]
    for number,row in enumerate(rows,1):
        try:
            if not isinstance(row,dict) or None in row:
                raise ValueError
            events.append(LogInput.model_validate(row))
        except ValueError as exc:
            raise ValueError(f"Invalid event {number}. Check required fields and timestamp offsets.") from exc
    return events


def event_values(event):
    values=event.model_dump(exclude={"source"})
    values["timestamp"]=event.timestamp.astimezone(timezone.utc).isoformat()
    if event.connection=="unknown":
        values["connection"]="connected" if event.event in UP else "disconnected" if event.event in DOWN else "unknown"
    return values


def store(db,file,events):
    db.flush()
    db.add_all(LogEvent(file_id=file.id,**event_values(event)) for event in events)


def summarize(events):
    errors=Counter()
    timeline=Counter()
    total=connection_events=0
    signals=Counter()
    disconnects=Counter()
    for e in events:
        total+=1
        timeline[e.timestamp[:13]+":00"]+=1
        connection_events+=e.connection!="unknown"
        if e.level in ("WARN","WARNING","ERROR","CRITICAL"):
            errors[e.code or e.event]+=1
        codes={e.code,e.event}
        if e.connection=="disconnected" and e.event!="USER_LOGOFF":
            disconnects[e.asset_id]+=1
        for label,known in PATTERNS.items():
            if codes & known:
                signals[label]+=1
    repeated=sum(count for count in disconnects.values() if count>1)
    if repeated:
        signals["Repeated disconnections"]=repeated
    return {"total":total,"errors":[{"label":key,"count":n} for key,n in errors.most_common()],
            "timeline":[{"label":key,"count":n} for key,n in sorted(timeline.items())],
            "patterns":[{"label":key,"count":n} for key,n in sorted(signals.items())],
            "connection_events":connection_events}

