"""Knowledge-base chunking and semantic retrieval backed by Qdrant and an external embedding API."""
import hashlib
import io
import json
import logging
import os
import re
from pathlib import Path
from threading import RLock

from sqlalchemy import delete, select, text

from backend import cache
from backend.config import settings
from backend.db import Asset, Chunk, Document, Historical, Session, VectorIndexState, now
from backend.embeddings import get_service
from backend.vector_store import DimensionMismatch, get_store, point_id

lock=RLock()
logger=logging.getLogger(__name__)
INTERNAL_KEYS=("entry_sha256","signature","entry_id")


class IndexStale(RuntimeError):
    """The stored vectors were produced by a different embedding model. A full reindex is required."""


def extract(name, content):
    suffix=Path(name).suffix.lower()
    if suffix==".pdf":
        import pymupdf
        with pymupdf.open(stream=content,filetype="pdf") as pdf:
            if pdf.needs_pass or len(pdf)>max(1,min(1500,int(os.getenv("KNOWLEDGE_MAX_PAGES","750")))):
                raise ValueError("Use an unencrypted PDF within the configured page limit.")
            sections=[(f"Page {i}",p.get_text()) for i,p in enumerate(pdf,1)]
    elif suffix==".docx":
        from docx import Document as WordDocument
        from zipfile import ZipFile
        with ZipFile(io.BytesIO(content)) as archive:
            if sum(item.file_size for item in archive.infolist())>25_000_000:
                raise ValueError("DOCX expands beyond 25 MB.")
        sections=[("Document", "\n".join(p.text for p in WordDocument(io.BytesIO(content)).paragraphs))]
    elif suffix in (".txt",".md"):
        text=content.decode("utf-8-sig")
        sections=[("Document",text)]
        if suffix==".md":
            sections=[]
            heading="Document"
            for part in re.split(r"(?m)(^#{1,6} .+$)", text):
                if part.startswith("#"):
                    heading=part.lstrip("# ").strip()
                elif part.strip():
                    sections.append((heading,part))
    else:
        raise ValueError("Upload PDF, DOCX, TXT or Markdown.")
    cleaned=[{"source":label,"text":re.sub(r"\s+"," ",text).strip()} for label,text in sections if text.strip()]
    if not cleaned:
        raise ValueError("No extractable text was found. Run OCR on scanned documents first.")
    max_chars = max(1,min(10_000_000,int(os.getenv("KNOWLEDGE_MAX_CHARS","2000000"))))
    if sum(len(row["text"]) for row in cleaned)>max_chars:
        raise ValueError(f"This document exceeds the {max_chars:,}-character extraction limit.")
    return cleaned


def write_chunks(db,doc):
    cfg=settings(db)
    size,overlap=cfg["chunk_size"],cfg["overlap"]
    db.execute(delete(Chunk).where(Chunk.document_id==doc.id))
    for section in doc.sections:
        text=section["text"]
        for start in range(0,len(text),size-overlap):
            end=min(start+size,len(text))
            db.add(Chunk(document_id=doc.id,source=section["source"],text=text[start:end]))
            if end==len(text):
                break


def add_document(db,title,category,sections,synthetic=False):
    digest=hashlib.sha256(" ".join(row["text"] for row in sections).encode()).hexdigest()
    if db.scalar(select(Document.id).where(Document.digest==digest)) is not None:
        raise ValueError("This document content is already in the knowledge base.")
    doc=Document(title=title,category=category,sections=sections,digest=digest,synthetic=synthetic)
    db.add(doc)
    db.flush()
    write_chunks(db,doc)
    return doc


def manifest(db):
    entries=[]
    for chunk, doc in db.execute(select(Chunk,Document).join(Document).order_by(Chunk.id)):
        entries.append({"kind":"knowledge","id":chunk.id,"document_id":doc.id,"title":doc.title,
                        "category":doc.category,"source":chunk.source,"text":chunk.text,"synthetic":doc.synthetic})
    for row,asset in db.execute(select(Historical,Asset).join(Asset).order_by(Historical.id)):
        entries.append({"kind":"historical","id":row.id,"title":row.symptoms,"category":"VPN",
                        "source":f"Historical incident {row.id}","asset_id":asset.id,"code":row.error_code,
                        "resolution":row.resolution,
                        "text":f"{row.symptoms}. {row.description} {row.error_code}. {asset.os}, VPN client {asset.client}, {asset.profile}. {row.resolution}"})
    digest=hashlib.sha256(json.dumps(entries,sort_keys=True).encode()).hexdigest()
    return entries,digest



def entry_hash(entry):
    return hashlib.sha256(json.dumps(entry,sort_keys=True).encode()).hexdigest()


def stale_message(state_signature, signature):
    return (f"The knowledge index was built with {state_signature} but the configured embedding model is "
            f"{signature}. Run a full reindex (Knowledge Base > Reindex, or python -m backend.manage reindex --recreate).")


def sync_index(recreate=False):
    """Bring the Qdrant collection in line with the knowledge base and historical incidents.

    Incremental by default: only new or changed entries are embedded and points for deleted entries are removed.
    `recreate=True` deletes the collection and re-embeds everything; use it only after changing the embedding model.
    """
    service=get_service()
    store=get_store()
    with lock:
        dimensions=service.dimensions()
        signature=service.signature
        with Session() as db:
            state=db.get(VectorIndexState,store.collection)
            entries,digest=manifest(db)
        if recreate:
            store.recreate(dimensions)
            existing={}
        else:
            store.ensure_collection(dimensions)
            if state is not None and state.signature!=signature:
                raise IndexStale(stale_message(state.signature,signature))
            existing=store.existing()
            foreign={sig for _,sig in existing.values() if sig!=signature}
            if foreign:
                raise IndexStale(stale_message(sorted(foreign)[0],signature))
        desired={point_id(entry["kind"],entry["id"]):entry for entry in entries}
        changed=[(pid,entry) for pid,entry in desired.items()
                 if existing.get(pid,(None,None))[0]!=entry_hash(entry)]
        vectors=service.embed_documents([entry["text"] for _,entry in changed]) if changed else []
        store.upsert([(pid,vector,{**entry,"entry_id":entry["id"],"entry_sha256":entry_hash(entry),"signature":signature})
                      for (pid,entry),vector in zip(changed,vectors)])
        removed=[pid for pid in existing if pid not in desired]
        if removed:
            store.delete(removed)
        with Session.begin() as db:
            row=db.get(VectorIndexState,store.collection)
            if row is None:
                row=VectorIndexState(collection=store.collection)
                db.add(row)
            config=service.config
            row.signature,row.provider,row.model=signature,config.provider,config.model
            row.dimensions,row.entries,row.digest,row.updated=dimensions,len(entries),digest,now()
        result={"entries":len(entries),"embedded":len(changed),"deleted":len(removed),
                "collection":store.collection,"dimensions":dimensions,"signature":signature,"recreated":recreate}
        logger.info("Vector index synchronized",extra={"event":"vector.synced","entries":len(entries),
                                                       "embedded":len(changed),"deleted":len(removed),
                                                       "collection":store.collection})
        return result


def rebuild(db=None,recreate=False):
    """Compatibility wrapper: synchronize the index and return the number of indexed entries."""
    return sync_index(recreate=recreate)["entries"]


def index_status(db):
    state=db.get(VectorIndexState,get_store().collection)
    if state is None:
        return "Pending"
    if state.signature!=get_service().signature:
        return "Stale"
    return "Indexed" if state.digest==manifest(db)[1] else "Pending"


def indexed(db):
    return index_status(db)=="Indexed"


def search(db,query,kind="knowledge",category=None,top_k=None,asset_id=None,codes=()):
    entries,digest=manifest(db)
    if not entries:
        return []
    top_k=top_k or settings(db)["top_k"]
    service=get_service()
    store=get_store()
    state=db.get(VectorIndexState,store.collection)
    if state is not None and state.signature!=service.signature:
        raise IndexStale(stale_message(state.signature,service.signature))
    if state is None or state.digest!=digest:
        # Keep retrieval consistent with the knowledge base, as the FAISS index did: embed only the changes.
        sync_index()
    store_cache=cache.get_cache()
    ttl=cache.ttl("RETRIEVAL_CACHE_TTL_SECONDS",300)
    cache_key=None
    if kind=="knowledge" and ttl and store_cache.enabled:
        # Only shared knowledge-base passages are cached. Historical incident results are never cached.
        request=json.dumps([query,category,top_k],ensure_ascii=False)
        cache_key=f"ret:v1:{service.signature}:{digest}:{hashlib.sha256(request.encode()).hexdigest()}"
        cached=store_cache.get(cache_key)
        if cached:
            try:
                return json.loads(cached)
            except ValueError:
                pass
    vector=service.embed_query(query)
    # Fetch a margin beyond top_k so equal scores at the cut-off are resolved by the deterministic order below.
    limit=top_k+5 if kind=="knowledge" else max(top_k*8,50)
    hits=sorted(store.search(vector,limit,kind=kind,category=category or None),
                key=lambda hit:(round(hit[0],6),hit[1].get("id",0)),reverse=True)
    rows=[]
    for score,payload in hits:
        row={key:value for key,value in payload.items() if key not in INTERNAL_KEYS}
        result={**row,"score":round(float(score),4)}
        if kind=="historical":
            result["metadata_match"]=int(row.get("asset_id")==asset_id)+int(row.get("code") in codes)
            result["citation"]=f"HIST-{row['id']:04d}"
        else:
            result["citation"]=f"DOC-{row['document_id']:04d} · {row['source']} · chunk {row['id']}"
        rows.append(result)
    if kind=="historical":
        rows.sort(key=lambda row:row["score"]+0.06*row["metadata_match"],reverse=True)
    rows=rows[:top_k]
    if cache_key:
        store_cache.set(cache_key,json.dumps(rows,ensure_ascii=False),ttl)
    return rows
def relevant_passages(db, query, limit=5, vpn=False):
    """Return relevant knowledge-base passages for support and incident workflows."""
    return search(
        db,
        query,
        kind="knowledge",
        category="VPN" if vpn else None,
        top_k=limit,
    )

__all__ = [
    "DimensionMismatch", "IndexStale", "add_document", "extract",
    "index_status", "indexed", "manifest", "rebuild",
    "relevant_passages", "search", "sync_index", "write_chunks"
]
