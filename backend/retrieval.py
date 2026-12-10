import hashlib
import io
import json
import os
import re
from functools import lru_cache
from pathlib import Path
from threading import RLock

from sqlalchemy import delete, select

from backend.config import EMBEDDING_MODEL, INDEX_DIR, settings
from backend.db import Asset, Chunk, Document, Historical

lock=RLock()


def extract(name, content):
    suffix=Path(name).suffix.lower()
    if suffix==".pdf":
        import pymupdf
        with pymupdf.open(stream=content,filetype="pdf") as pdf:
            if pdf.needs_pass or len(pdf)>150:
                raise ValueError("Use an unencrypted PDF of up to 150 pages.")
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
    if not cleaned or sum(len(row["text"]) for row in cleaned)>400_000:
        raise ValueError("Provide a document with 1 to 400,000 extractable characters.")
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


@lru_cache(maxsize=1)
def embedding_model():
    from sentence_transformers import SentenceTransformer
    return SentenceTransformer(EMBEDDING_MODEL,device="cpu")


def manifest(db):
    entries=[]
    for chunk, doc in db.execute(select(Chunk,Document).join(Document).order_by(Chunk.id)):
        entries.append({"kind":"knowledge","id":chunk.id,"document_id":doc.id,"title":doc.title,
                        "category":doc.category,"source":chunk.source,"text":chunk.text})
    for row,asset in db.execute(select(Historical,Asset).join(Asset).order_by(Historical.id)):
        entries.append({"kind":"historical","id":row.id,"title":row.symptoms,"category":"VPN",
                        "source":f"Historical incident {row.id}","asset_id":asset.id,"code":row.error_code,
                        "resolution":row.resolution,
                        "text":f"{row.symptoms}. {row.description} {row.error_code}. {asset.os}, VPN client {asset.client}, {asset.profile}. {row.resolution}"})
    digest=hashlib.sha256(json.dumps([EMBEDDING_MODEL,entries],sort_keys=True).encode()).hexdigest()
    return entries,digest


def indexed(db):
    _,digest=manifest(db)
    return (INDEX_DIR / f"{digest}.faiss").exists()


@lru_cache(maxsize=1)
def load_index(digest,texts):
    import faiss

    INDEX_DIR.mkdir(parents=True,exist_ok=True)
    file=INDEX_DIR / f"{digest}.faiss"
    if file.exists():
        return faiss.read_index(str(file))
    model=embedding_model()
    vectors=model.encode(texts,normalize_embeddings=True,convert_to_numpy=True,show_progress_bar=False)
    index=faiss.IndexFlatIP(vectors.shape[1])
    index.add(vectors)
    staging=file.with_suffix(".tmp")
    faiss.write_index(index,str(staging))
    os.replace(staging,file)
    return index


def rebuild(db):
    entries,digest=manifest(db)
    with lock:
        if entries:
            load_index(digest,tuple(row["text"] for row in entries))
        for file in INDEX_DIR.glob("*.faiss"):
            if file.stem!=digest and re.fullmatch(r"[a-f0-9]{64}",file.stem):
                file.unlink(missing_ok=True)
    return len(entries)


def search(db,query,kind="knowledge",category=None,top_k=None,asset_id=None,codes=()):
    entries,digest=manifest(db)
    if not entries:
        return []
    top_k=top_k or settings(db)["top_k"]
    with lock:
        index=load_index(digest,tuple(row["text"] for row in entries))
        vector=embedding_model().encode([query],normalize_embeddings=True,convert_to_numpy=True,show_progress_bar=False)
        scores,positions=index.search(vector,len(entries))
    rows=[]
    for score,pos in zip(scores[0],positions[0]):
        row=entries[int(pos)]
        if row["kind"]!=kind or (category and row["category"]!=category):
            continue
        result={**row,"score":round(float(score),4)}
        if kind=="historical":
            result["metadata_match"]=int(row["asset_id"]==asset_id)+int(row["code"] in codes)
            result["citation"]=f"HIST-{row['id']:04d}"
        else:
            result["citation"]=f"DOC-{row['document_id']:04d} · {row['source']} · chunk {row['id']}"
        rows.append(result)
    if kind=="historical":
        rows.sort(key=lambda row:row["score"]+0.06*row["metadata_match"],reverse=True)
    return rows[:top_k]

