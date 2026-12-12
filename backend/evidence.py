"""Evidence traceability: original uploads, per-investigation provenance and AI citations.

Three layers are kept apart on purpose:
* EvidenceArtifact: the original uploaded bytes with a SHA-256 hash (raw evidence, never AI output).
* EvidenceProvenance: which investigation collected an evidence record, from where, by which agent, and the
  SHA-256 of its content at collection time. `origin` says whether it was observed, derived by deterministic code
  or retrieved from the knowledge base.
* EvidenceCitation: links from findings (hypotheses, diagnostics, recommendations...) to the evidence they cite.
  AI-generated findings are flagged and are interpretations, not verified facts.
"""
import hashlib
import json
import os
import re

from sqlalchemy import ForeignKey, String, UniqueConstraint, select
from sqlalchemy.orm import Mapped, mapped_column

from backend.db import Blob, Evidence, LongText, Record

SOURCE_TYPES={
    # Evidence.kind: (source_type, origin)
    "incident":("incident_record","observed"),
    "asset":("asset_inventory","observed"),
    "log":("log_event","observed"),
    "operator note":("operator_note","observed"),
    "recovery":("recovery_telemetry","observed"),
    "pattern":("log_pattern","derived"),
    "knowledge":("knowledge_chunk","retrieved"),
    "historical":("historical_incident","retrieved"),
}
NOTICE=("Evidence records are original observations, deterministic computations over them, or retrieved reference "
        "material. Findings are AI-generated interpretations unless marked otherwise and are not verified facts.")


class EvidenceArtifact(Record):
    __tablename__="evidence_artifacts"
    kind: Mapped[str]=mapped_column(String(32))
    filename: Mapped[str]=mapped_column(LongText)
    content_type: Mapped[str]=mapped_column(default="application/octet-stream")
    size_bytes: Mapped[int]
    sha256: Mapped[str]=mapped_column(String(64),index=True)
    content: Mapped[bytes | None]=mapped_column(Blob,deferred=True)
    stored: Mapped[bool]=mapped_column(default=True)
    incident_id: Mapped[int | None]=mapped_column(ForeignKey("incidents.id",ondelete="SET NULL"))
    log_file_id: Mapped[int | None]=mapped_column(ForeignKey("log_files.id",ondelete="SET NULL"),index=True)
    document_id: Mapped[int | None]=mapped_column(ForeignKey("documents.id",ondelete="CASCADE"),index=True)

    def data(self):
        return {k:v for k,v in super().data().items() if k!="content"}


class EvidenceProvenance(Record):
    __tablename__="evidence_provenance"
    __table_args__=(UniqueConstraint("investigation_id","evidence_id",name="uq_provenance_investigation_evidence"),)
    investigation_id: Mapped[int]=mapped_column(ForeignKey("investigations.id",ondelete="CASCADE"),index=True)
    incident_id: Mapped[int]=mapped_column(ForeignKey("incidents.id",ondelete="CASCADE"),index=True)
    evidence_id: Mapped[str]=mapped_column(String(24),ForeignKey("evidence.id",ondelete="CASCADE"),index=True)
    origin: Mapped[str]=mapped_column(String(16))
    source_type: Mapped[str]=mapped_column(String(40))
    source_filename: Mapped[str | None]=mapped_column(LongText)
    source_ref: Mapped[str]=mapped_column(LongText)
    document_id: Mapped[int | None]
    chunk_id: Mapped[int | None]
    log_file_id: Mapped[int | None]
    log_event_id: Mapped[int | None]
    artifact_id: Mapped[int | None]
    page_ref: Mapped[str | None]=mapped_column(LongText)
    line_ref: Mapped[str | None]=mapped_column(String(64))
    content_sha256: Mapped[str]=mapped_column(String(64))
    collected_by: Mapped[str]=mapped_column(String(80))
    relevance: Mapped[float | None]


class EvidenceCitation(Record):
    __tablename__="evidence_citations"
    investigation_id: Mapped[int]=mapped_column(ForeignKey("investigations.id",ondelete="CASCADE"),index=True)
    evidence_id: Mapped[str]=mapped_column(String(24),ForeignKey("evidence.id",ondelete="CASCADE"),index=True)
    finding_type: Mapped[str]=mapped_column(String(32))
    finding_id: Mapped[int | None]
    stance: Mapped[str]=mapped_column(String(16),default="cites")
    agent: Mapped[str]=mapped_column(String(80))
    ai_generated: Mapped[bool]=mapped_column(default=True)
    summary: Mapped[str]=mapped_column(LongText,default="")


def content_hash(content):
    """SHA-256 of the canonical JSON form of an evidence record's content."""
    canonical=json.dumps(content,sort_keys=True,separators=(",",":"),ensure_ascii=False,default=str)
    return hashlib.sha256(canonical.encode()).hexdigest()


def store_artifact(db, kind, filename, data, content_type=None, incident_id=None, log_file_id=None, document_id=None):
    """Keep the original uploaded bytes with their SHA-256 hash."""
    limit=int(os.getenv("EVIDENCE_MAX_STORED_BYTES","5000000"))
    keep=len(data)<=limit
    artifact=EvidenceArtifact(kind=kind,filename=filename,content_type=content_type or "application/octet-stream",
                              size_bytes=len(data),sha256=hashlib.sha256(data).hexdigest(),
                              content=data if keep else None,stored=keep,incident_id=incident_id,
                              log_file_id=log_file_id,document_id=document_id)
    db.add(artifact)
    db.flush()
    return artifact


def _references(db, row):
    content=row.content or {}
    refs={"source_ref":row.source,"source_filename":None,"document_id":None,"chunk_id":None,"log_file_id":None,
          "log_event_id":None,"artifact_id":None,"page_ref":None,"line_ref":None}
    if row.kind in ("log","recovery"):
        match=re.fullmatch(r"LOG-(\d+)/(\d+)",row.source or "")
        if match:
            refs["log_file_id"],refs["log_event_id"]=int(match[1]),int(match[2])
        refs["source_filename"]=content.get("file")
        if refs["log_file_id"]:
            refs["artifact_id"]=db.scalar(select(EvidenceArtifact.id).where(
                EvidenceArtifact.log_file_id==refs["log_file_id"]).order_by(EvidenceArtifact.id).limit(1))
    elif row.kind=="knowledge":
        refs.update(source_filename=content.get("title"),document_id=content.get("document_id"),
                    chunk_id=content.get("id"),page_ref=content.get("source"))
        if refs["document_id"]:
            refs["artifact_id"]=db.scalar(select(EvidenceArtifact.id).where(
                EvidenceArtifact.document_id==refs["document_id"]).order_by(EvidenceArtifact.id).limit(1))
    elif row.kind=="historical":
        refs["source_filename"]=content.get("source")
    return refs


def record_provenance(db, investigation_id, incident_id, evidence_ids, agent):
    """Record where each evidence record came from for one investigation. Existing links are left unchanged."""
    ids=list(dict.fromkeys(evidence_ids))
    if not ids:
        return 0
    known=set(db.scalars(select(EvidenceProvenance.evidence_id).where(
        EvidenceProvenance.investigation_id==investigation_id,EvidenceProvenance.evidence_id.in_(ids))))
    rows=db.scalars(select(Evidence).where(Evidence.id.in_([i for i in ids if i not in known]))).all()
    for row in rows:
        source_type,origin=SOURCE_TYPES.get(row.kind,(row.kind,"observed"))
        db.add(EvidenceProvenance(investigation_id=investigation_id,incident_id=incident_id,evidence_id=row.id,
                                  origin=origin,source_type=source_type,content_sha256=content_hash(row.content),
                                  collected_by=agent,relevance=row.relevance,**_references(db,row)))
    return len(rows)


def record_citations(db, investigation_id, finding_type, finding_id, agent, ai_generated, summary="", **groups):
    """Link one finding to the evidence IDs it cites. groups: stance=[evidence ids], e.g. supports=[...]."""
    valid=set(db.scalars(select(Evidence.id).where(Evidence.id.in_([i for ids in groups.values() for i in ids]))))
    count=0
    for stance,ids in groups.items():
        for evidence_id in dict.fromkeys(ids):
            if evidence_id in valid:
                db.add(EvidenceCitation(investigation_id=investigation_id,evidence_id=evidence_id,
                                        finding_type=finding_type,finding_id=finding_id,stance=stance,agent=agent,
                                        ai_generated=ai_generated,summary=str(summary)[:500]))
                count+=1
    return count


def investigation_evidence(db, investigation_id):
    """Evidence used by one investigation with provenance, integrity status and the findings that cite it."""
    links=db.execute(select(EvidenceProvenance,Evidence).join(Evidence,Evidence.id==EvidenceProvenance.evidence_id)
                     .where(EvidenceProvenance.investigation_id==investigation_id)
                     .order_by(EvidenceProvenance.id)).all()
    citations=db.scalars(select(EvidenceCitation).where(EvidenceCitation.investigation_id==investigation_id)
                         .order_by(EvidenceCitation.id)).all()
    cited={}
    for citation in citations:
        cited.setdefault(citation.evidence_id,[]).append(citation.data())
    evidence=[]
    for link,row in links:
        current=content_hash(row.content)
        evidence.append({**link.data(),"kind":row.kind,"timestamp":row.timestamp,"content":row.content,
                         "integrity":{"recorded_sha256":link.content_sha256,"current_sha256":current,
                                      "intact":current==link.content_sha256},
                         "cited_by":cited.get(row.id,[])})
    return {"investigation_id":investigation_id,"notice":NOTICE,"evidence":evidence,
            "findings":[citation.data() for citation in citations]}


def verify_artifact(artifact, data):
    if data is None:
        return {"artifact_id":artifact.id,"sha256":artifact.sha256,"stored":False,"intact":None,
                "detail":"The original bytes exceeded EVIDENCE_MAX_STORED_BYTES; only the hash was kept."}
    current=hashlib.sha256(data).hexdigest()
    return {"artifact_id":artifact.id,"sha256":artifact.sha256,"current_sha256":current,"stored":True,
            "intact":current==artifact.sha256,"size_bytes":len(data)}
