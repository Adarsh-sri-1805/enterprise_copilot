from datetime import datetime,timedelta,timezone

from sqlalchemy import delete, select

from backend.db import Activity, Asset, Document, Historical, Incident, LogFile
from backend.logs import store
from backend.retrieval import add_document
from backend.schemas import LogInput
from datasets.evidence.fixtures import CASES, DOCUMENTS, EVENTS, asset_id

EXTRA_DOCS=(
    ("KB-09","Gateway availability runbook","GATEWAY_UNREACHABLE. Compare reachability from a second managed network. Check the gateway maintenance window and escalate regional failures to Network Operations."),
    ("KB-10","Expired credential policy","CREDENTIAL_EXPIRED. Use the approved self-service credential renewal process and start a fresh VPN sign-in. Verify internal access after authentication."),
)
EXTRA_CASES=(
    ("Gateway unavailable","The branch gateway stopped accepting connections while the device was online.","GATEWAY_UNREACHABLE"),
    ("Expired credentials and unstable link","A reconnect failed during a link change after the user received a credential renewal notice.","CREDENTIAL_EXPIRED"),
)
BASE=datetime(2026,10,5,9,tzinfo=timezone.utc)
ALL_CASES=CASES+EXTRA_CASES
FAILURES={**EVENTS,"GATEWAY_UNREACHABLE":"Managed gateway did not respond to connection attempts",
          "CREDENTIAL_EXPIRED":"Identity provider reported expired credentials"}


def seed(db,reset=False):
    initialized=db.get(Asset,"SYN-001") is not None
    if initialized and not reset:
        return
    if reset:
        for model in (Document,LogFile):
            db.execute(delete(model).where(model.synthetic.is_(True)))
        db.execute(delete(Historical))
    for i in range(20):
        if db.get(Asset,asset_id(i)) is None:
            db.add(Asset(id=asset_id(i),owner=f"Demo User {i+1:02d}",os="Windows 11" if i%3 else "macOS 15",
                         client="5.2.0" if i==0 else "5.4.2",profile="corporate-v2" if i==5 else "corporate-v3"))
    db.flush()
    for _,title,text in DOCUMENTS+EXTRA_DOCS:
        if db.scalar(select(Document.id).where(Document.title==title)) is None:
            add_document(db,title,"VPN", [{"source":"Runbook","text":text}], True)
    for i,(title,description,code) in enumerate(ALL_CASES):
        name=f"[Synthetic] {title}"
        incident=db.scalar(select(Incident).where(Incident.synthetic.is_(True), Incident.title==name))
        time=BASE+timedelta(days=i)
        if incident is None and not initialized:
            status=("Open","Investigating","Awaiting Confirmation","Resolved","Escalated")[i%5]
            incident=Incident(title=name,description=description,category="VPN",severity=("Medium","High","Low")[i%3],
                              asset_id=asset_id(i),status=status,created=time.isoformat(),
                              occurred=(time+timedelta(minutes=20)).isoformat(),synthetic=True)
            db.add(incident)
            db.flush()
        for phase in ("before","after"):
            file=LogFile(name=f"Synthetic {asset_id(i)} · {phase} resolution",synthetic=True,
                         incident_id=incident.id if incident and phase=="before" else None)
            db.add(file)
            events=[]
            for j in range(25):
                timestamp=time+timedelta(minutes=j+(60 if phase=="after" else 0))
                event,level,message=("HEARTBEAT_OK","INFO","Gateway heartbeat acknowledged")
                selected=code if j==20 else "LINK_LOSS" if i==11 else code
                if phase=="before" and (j==20 or (j==22 and code in ("LINK_LOSS","GATEWAY_UNREACHABLE","CREDENTIAL_EXPIRED"))):
                    event,level,message=selected,"WARN",FAILURES[selected]
                elif phase=="before" and j>20:
                    event,level,message="FOLLOWUP_PENDING","INFO","Awaiting operator follow-up"
                elif j==0:
                    event,message="TUNNEL_UP","VPN session connected"
                elif j==5 or (phase=="after" and j==20):
                    event,message="ACCESS_OK","Internal application responded"
                if phase=="after" and code=="PEER_CLOSED":
                    event,level,message="TELEMETRY_MISSING","INFO","No correlated gateway response was collected"
                events.append(LogInput(timestamp=timestamp,asset_id=asset_id(i),level=level,event=event,
                                       code=event if level=="WARN" else "",message=message))
            store(db,file,events)
    file=LogFile(name="Synthetic fleet · healthy connections",synthetic=True)
    db.add(file)
    store(db,file,[LogInput(timestamp=BASE+timedelta(minutes=j),asset_id=asset_id(i),level="INFO",
                            event="TUNNEL_UP" if j==0 else "USER_LOGOFF" if j==49 else "HEARTBEAT_OK",
                            message="Healthy managed VPN session")
                   for i in range(12,20) for j in range(50)])
    for i in range(40):
        index=i%len(ALL_CASES)
        title,description,code=ALL_CASES[index]
        remedies={
            "CLIENT_UNSUPPORTED":"Upgraded to supported VPN client 5.4.2.",
            "LINK_LOSS":"Moved to stable wired network.",
            "MFA_EXPIRED":"Completed a fresh MFA challenge.",
            "DNS_TIMEOUT":"Verified corporate DNS after reapplying managed profile.",
            "IDLE_LIMIT":"Reconnected under the approved idle policy.",
            "PROFILE_MISMATCH":"Refreshed the corporate-v3 profile.",
            "PEER_CLOSED":"Escalated pending gateway correlation.",
            "GATEWAY_UNREACHABLE":"Restored gateway service after failover.",
            "CREDENTIAL_EXPIRED":"Renewed credentials through self-service and confirmed stable access.",
        }
        db.add(Historical(asset_id=asset_id(index),symptoms=title,error_code=code,description=description,
                          resolution=remedies[code],created=(BASE-timedelta(days=45-i)).isoformat()))
    db.add(Activity(event="Synthetic evidence reset" if reset else "Synthetic dataset loaded"))

