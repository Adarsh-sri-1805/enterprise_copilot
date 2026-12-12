"""Evidence traceability: raw uploads with SHA-256, provenance per investigation, integrity checks, citations."""
import hashlib

from sqlalchemy import select

from backend.db import Session

LOG=(b"timestamp,asset_id,level,event,code,connection,message\n"
     b"2026-11-01T10:00:00+00:00,SYN-002,INFO,TUNNEL_UP,,connected,VPN session connected\n"
     b"2026-11-01T10:05:00+00:00,SYN-002,WARN,LINK_LOSS,LINK_LOSS,disconnected,Wi-Fi link dropped\n")


def make_incident(client, title="Evidence test"):
    response=client.post("/api/incidents",json={"title":title,"description":"Tunnel drops on home Wi-Fi",
                                                "category":"VPN","severity":"Medium","asset_id":"SYN-002",
                                                "occurred":"2026-11-01T10:04:00+00:00"})
    assert response.status_code==201, response.text
    return response.json()["id"]


def test_log_upload_keeps_original_bytes_and_hash(client,indexed):
    incident_id=make_incident(client)
    response=client.post("/api/logs",files={"file":("wifi.csv",LOG,"text/csv")},data={"incident_id":str(incident_id)})
    assert response.status_code==201, response.text
    artifacts=client.get("/api/evidence/artifacts",params={"incident_id":incident_id}).json()
    assert len(artifacts)==1
    artifact=artifacts[0]
    assert artifact["sha256"]==hashlib.sha256(LOG).hexdigest() and artifact["size_bytes"]==len(LOG)
    assert artifact["log_file_id"]==response.json()["id"] and "content" not in artifact
    assert client.get(f"/api/evidence/artifacts/{artifact['id']}/verify").json()["intact"] is True
    download=client.get(f"/api/evidence/artifacts/{artifact['id']}/download")
    assert download.content==LOG and download.headers["x-content-sha256"]==artifact["sha256"]


def test_collected_evidence_has_provenance_and_integrity(client,indexed):
    from backend.db import Investigation
    incident_id=make_incident(client,"Provenance test")
    client.post("/api/logs",files={"file":("wifi.csv",LOG.replace(b"SYN-002",b"SYN-002"),"text/csv")},
                data={"incident_id":str(incident_id)})
    assert client.post(f"/api/incidents/{incident_id}/evidence").status_code==200
    with Session() as db:
        investigation_id=db.scalar(select(Investigation.id).where(Investigation.incident_id==incident_id)
                                   .order_by(Investigation.id.desc()))
    trail=client.get(f"/api/investigations/{investigation_id}/evidence").json()
    assert trail["incident_id"]==incident_id and "not verified facts" in trail["notice"]
    by_type={}
    for item in trail["evidence"]:
        by_type.setdefault(item["source_type"],[]).append(item)
        assert item["integrity"]["intact"] is True and len(item["content_sha256"])==64
        assert item["collected_by"]=="Workbench evidence collection"
    log=by_type["log_event"][0]
    assert log["origin"]=="observed" and log["source_filename"]=="wifi.csv"
    assert log["log_file_id"] and log["log_event_id"] and log["artifact_id"]
    assert log["content"]["message"] in ("VPN session connected","Wi-Fi link dropped")
    knowledge=by_type["knowledge_chunk"][0]
    assert knowledge["origin"]=="retrieved" and knowledge["document_id"] and knowledge["chunk_id"]
    assert knowledge["page_ref"]=="Runbook" and knowledge["source_filename"]
    assert by_type["incident_record"][0]["origin"]=="observed"
    assert by_type["log_pattern"][0]["origin"]=="derived"


def test_tampering_is_detected(client,indexed):
    from backend.db import Evidence
    from backend.evidence import EvidenceProvenance
    incident_id=make_incident(client,"Tamper test")
    client.post(f"/api/incidents/{incident_id}/evidence")
    with Session.begin() as db:
        link=db.scalar(select(EvidenceProvenance).where(EvidenceProvenance.incident_id==incident_id,
                                                        EvidenceProvenance.source_type=="incident_record"))
        evidence_id=link.evidence_id
        assert client.get(f"/api/evidence/{evidence_id}/verify").json()["intact"] is True
        row=db.get(Evidence,evidence_id)
        row.content={**row.content,"description":"altered after collection"}
    result=client.get(f"/api/evidence/{evidence_id}/verify").json()
    assert result["intact"] is False and result["provenance"][0]["intact"] is False


def test_citations_ignore_unknown_evidence_ids(client):
    from backend.db import Evidence, Incident, Investigation
    from backend.evidence import EvidenceCitation, record_citations
    with Session.begin() as db:
        incident=Incident(title="Citation test",description="x",category="VPN",severity="Low",status="Open")
        db.add(incident)
        db.flush()
        investigation=Investigation(incident_id=incident.id)
        db.add(investigation)
        db.add(Evidence(id="EV-"+"c"*20,incident_id=incident.id,kind="incident",source="INC",content={"a":1},
                        timestamp="2026-01-01T00:00:00+00:00",relevance=1.0))
        db.flush()
        count=record_citations(db,investigation.id,"hypothesis",1,"Investigation Agent",True,"cause",
                               supports=["EV-"+"c"*20,"EV-fabricated000000000"])
        investigation_id=investigation.id
    assert count==1
    with Session() as db:
        rows=db.scalars(select(EvidenceCitation).where(EvidenceCitation.investigation_id==investigation_id)).all()
        assert [(r.evidence_id,r.ai_generated,r.stance) for r in rows]==[("EV-"+"c"*20,True,"supports")]
