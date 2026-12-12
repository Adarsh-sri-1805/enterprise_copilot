import hashlib
import io
import json
import os
import re
from functools import lru_cache
from pathlib import Path
from threading import RLock

from sqlalchemy import delete, select, text

from backend.config import EMBEDDING_MODEL, INDEX_DIR, settings
from backend.db import Asset, Chunk, Document, Historical

lock=RLock()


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


@lru_cache(maxsize=1)
def embedding_model():
    from sentence_transformers import SentenceTransformer
    return SentenceTransformer(EMBEDDING_MODEL,device="cpu")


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
    digest=hashlib.sha256(json.dumps([EMBEDDING_MODEL,entries],sort_keys=True).encode()).hexdigest()
    return entries,digest


def install_catalog_revision(connection):
    """Track only corpus changes; ticket and chat writes leave the index warm."""
    connection.exec_driver_sql("CREATE TABLE IF NOT EXISTS rag_catalog_revision (id INTEGER PRIMARY KEY, revision INTEGER NOT NULL)")
    connection.exec_driver_sql("INSERT OR IGNORE INTO rag_catalog_revision VALUES (1, 0)")
    for table in ("documents", "document_chunks", "historical_incidents", "assets"):
        for operation in ("INSERT", "UPDATE", "DELETE"):
            name = f"rag_revision_{table}_{operation.lower()}"
            connection.exec_driver_sql(
                f"CREATE TRIGGER IF NOT EXISTS {name} AFTER {operation} ON {table} "
                "BEGIN UPDATE rag_catalog_revision SET revision = revision + 1 WHERE id = 1; END"
            )


_catalog = None


def catalog(db):
    global _catalog
    with lock:
        revision = db.scalar(text("SELECT revision FROM rag_catalog_revision WHERE id = 1"))
        key = (db.get_bind(), revision)
        if _catalog is not None and _catalog[0] == key:
            return _catalog[1]
        entries, digest = manifest(db)
        snapshot = Catalog(entries, digest)
        # A concurrent corpus edit must not publish an inconsistent snapshot.
        if revision == db.scalar(text("SELECT revision FROM rag_catalog_revision WHERE id = 1")):
            _catalog = key, snapshot
        return snapshot


def indexed(db):
    return (INDEX_DIR / f"{catalog(db).digest}.faiss").exists()


@lru_cache(maxsize=1)
def load_index(digest, texts):
    import faiss

    INDEX_DIR.mkdir(parents=True, exist_ok=True)
    file = INDEX_DIR / f"{digest}.faiss"
    if file.exists():
        return faiss.read_index(str(file))
    model = embedding_model()
    index = faiss.IndexFlatIP(model.get_sentence_embedding_dimension())
    for start in range(0,len(texts),128):
        vectors = model.encode(texts[start:start+128], batch_size=32, normalize_embeddings=True,
                               convert_to_numpy=True, show_progress_bar=False)
        index.add(vectors)
    staging = file.with_suffix(".tmp")
    faiss.write_index(index, str(staging))
    os.replace(staging, file)
    return index


def rebuild(db, *, warm=False):
    with lock:
        snapshot = catalog(db)
        if snapshot.entries:
            snapshot.index()
            if warm:
                embedding_model()
        for file in INDEX_DIR.glob("*.faiss"):
            if file.stem != snapshot.digest and re.fullmatch(r"[a-f0-9]{64}", file.stem):
                file.unlink(missing_ok=True)
    return len(snapshot.entries)


@lru_cache(maxsize=96)
def query_embedding(query):
    return embedding_model().encode([query], normalize_embeddings=True, convert_to_numpy=True, show_progress_bar=False)


class Catalog:
    def __init__(self, entries, digest):
        self.entries = entries
        self.digest = digest
        self.texts = tuple(row["text"] for row in entries)
        self.cached_search = lru_cache(maxsize=128)(self.rank)

    def index(self):
        return load_index(self.digest, self.texts)

    def rank(self, query, kind, category, limit, asset_id, codes):
        # Exact top-k is sufficient without a category or historical context boost.
        if kind == "knowledge" and not category:
            count = min(len(self.entries), limit + sum(row["kind"] != kind for row in self.entries))
        else:
            count = len(self.entries)
        scores, positions = self.index().search(query_embedding(query), count)
        rows = []
        for score, pos in zip(scores[0], positions[0]):
            row = self.entries[int(pos)]
            if row["kind"] != kind or (category and row["category"] != category):
                continue
            result = {**row, "score": round(float(score), 4)}
            if kind == "historical":
                result["metadata_match"] = int(row["asset_id"] == asset_id) + int(row["code"] in codes)
                result["citation"] = f"HIST-{row['id']:04d}"
            else:
                result["citation"] = f"DOC-{row['document_id']:04d} ? {row['source']} ? chunk {row['id']}"
            rows.append(result)
            if kind == "knowledge" and len(rows) == limit:
                break
        if kind == "historical":
            rows.sort(key=lambda row: row["score"] + 0.06 * row["metadata_match"], reverse=True)
        return tuple(rows[:limit])


def search(db, query, kind="knowledge", category=None, top_k=None, asset_id=None, codes=()):
    with lock:
        snapshot = catalog(db)
        if not snapshot.entries:
            return []
        limit = top_k or settings(db)["top_k"]
        rows = snapshot.cached_search(" ".join(query.split()), kind, category, limit, asset_id, tuple(sorted(set(codes))))
        return [row.copy() for row in rows]


def relevant_passages(db, query, *, limit=4, vpn=False):
    """Rerank semantic matches with lexical overlap and keep one passage per page."""
    stop = {"the","and","was","can","how","what","this","with","from","user","issue","service","other"}
    def terms(value):
        return {word for word in re.findall(r"[a-z0-9_]{3,}", value.casefold()) if word not in stop}
    target = terms(query)
    candidates=search(db,query,top_k=max(12,limit*3))
    scored=[]
    for row in candidates:
        document_terms=terms(row["title"]+" "+row["text"])
        if vpn and not ({"vpn","anyconnect","ipsec","ikev2","tunnel","wireguard","openvpn"} & document_terms):
            continue
        overlap=len(target & document_terms)
        score=row["score"]
        if score < (0.22 if overlap else 0.38):
            continue
        scored.append((score+min(overlap,5)*0.035,row))
    result=[]
    seen=set()
    for _,row in sorted(scored,key=lambda item:item[0],reverse=True):
        page=(row["document_id"],row["source"])
        if page not in seen:
            seen.add(page)
            result.append(row)
        if len(result)>=limit:
            break
    return result
