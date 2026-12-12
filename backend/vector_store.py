"""Qdrant vector storage for knowledge passages and historical incidents.

QDRANT_URL selects Qdrant Cloud (or any Qdrant server). Without it, an embedded on-disk Qdrant under
runtime/qdrant-local is used for local development, through the same client API.
"""
import logging
import os
import threading
import uuid

from backend.db import ROOT

logger=logging.getLogger(__name__)
NAMESPACE=uuid.UUID("5b8f3c1e-4a8e-4c4f-9a64-1f3e2d6c7b90")
PAYLOAD_INDEXES={"kind":"keyword","category":"keyword","asset_id":"keyword","code":"keyword",
                 "document_id":"integer","signature":"keyword"}


class VectorStoreError(RuntimeError):
    pass


class DimensionMismatch(VectorStoreError):
    pass


def point_id(kind, entry_id):
    """Stable point ID per knowledge entry, so re-indexing replaces points instead of duplicating them."""
    return str(uuid.uuid5(NAMESPACE,f"{kind}:{entry_id}"))


class QdrantStore:
    def __init__(self, client, collection, local=False, location="cloud"):
        self.client=client
        self.collection=collection
        self.local=local
        self.location=location

    @classmethod
    def from_env(cls):
        try:
            from qdrant_client import QdrantClient
        except ImportError:
            raise VectorStoreError("qdrant-client is not installed (pip install -r requirements.txt).") from None
        collection=os.getenv("QDRANT_COLLECTION_NAME","").strip() or "enterprise_copilot_knowledge"
        url=os.getenv("QDRANT_URL","").strip()
        if url==":memory:":
            return cls(QdrantClient(location=":memory:"),collection,local=True,location="memory")
        if url:
            client=QdrantClient(url=url,api_key=os.getenv("QDRANT_API_KEY","").strip() or None,
                                timeout=int(float(os.getenv("QDRANT_TIMEOUT_SECONDS","10"))),prefer_grpc=False)
            return cls(client,collection,location="cloud")
        path=ROOT / os.getenv("QDRANT_LOCAL_PATH","runtime/qdrant-local")
        path.mkdir(parents=True,exist_ok=True)
        return cls(QdrantClient(path=str(path)),collection,local=True,location=f"local:{path.name}")

    def _call(self, action, function, *args, **kwargs):
        try:
            return function(*args,**kwargs)
        except VectorStoreError:
            raise
        except Exception as exc:
            status=getattr(exc,"status_code",None)
            hint=" Check QDRANT_API_KEY." if status in (401,403) else " Check QDRANT_URL and network access." if status is None else ""
            raise VectorStoreError(f"Qdrant {action} failed ({type(exc).__name__}"
                                   f"{f' HTTP {status}' if status else ''}).{hint}") from exc

    def validate_connection(self):
        self._call("connection check",self.client.get_collections)
        return True

    def exists(self):
        return self._call("collection lookup",self.client.collection_exists,self.collection)

    def vector_size(self):
        info=self._call("collection lookup",self.client.get_collection,self.collection)
        vectors=info.config.params.vectors
        if isinstance(vectors,dict):
            if "" in vectors:
                vectors=vectors[""]
            else:
                raise DimensionMismatch(f"Collection {self.collection} uses named vectors; expected one unnamed vector.")
        return vectors.size

    def ensure_collection(self, dimensions):
        """Create the collection when missing. An existing collection must have the expected dimensionality."""
        from qdrant_client import models

        if self.exists():
            size=self.vector_size()
            if size!=dimensions:
                raise DimensionMismatch(f"Qdrant collection {self.collection} stores {size}-dimensional vectors but "
                                        f"the embedding model produces {dimensions}. Run a full reindex.")
            created=False
        else:
            self._call("collection creation",self.client.create_collection,self.collection,
                       vectors_config=models.VectorParams(size=dimensions,distance=models.Distance.COSINE))
            created=True
            logger.info("Created Qdrant collection %s (%d dimensions, cosine)",self.collection,dimensions,
                        extra={"event":"vector.collection_created","collection":self.collection})
        if not self.local:
            # Qdrant Cloud may reject filtering on unindexed payload fields, so index every filtered field.
            schema={"keyword":models.PayloadSchemaType.KEYWORD,"integer":models.PayloadSchemaType.INTEGER}
            for field,kind in PAYLOAD_INDEXES.items():
                self._call("payload index creation",self.client.create_payload_index,self.collection,field,
                           field_schema=schema[kind],wait=True)
        return created

    def recreate(self, dimensions):
        """Delete and recreate the collection. Only used by an explicit full reindex."""
        if self.exists():
            self._call("collection deletion",self.client.delete_collection,self.collection)
            logger.warning("Deleted Qdrant collection %s for a full re-embedding",self.collection,
                           extra={"event":"vector.collection_recreated","collection":self.collection})
        return self.ensure_collection(dimensions)

    def existing(self):
        """Map point ID to (entry_sha256, signature) for every stored point."""
        points={}
        offset=None
        while True:
            batch,offset=self._call("scroll",self.client.scroll,self.collection,limit=256,offset=offset,
                                    with_payload=["entry_sha256","signature"],with_vectors=False)
            for point in batch:
                payload=point.payload or {}
                points[str(point.id)]=(payload.get("entry_sha256"),payload.get("signature"))
            if offset is None:
                return points

    def upsert(self, points, batch_size=64):
        from qdrant_client import models

        for start in range(0,len(points),batch_size):
            batch=[models.PointStruct(id=pid,vector=vector,payload=payload)
                   for pid,vector,payload in points[start:start+batch_size]]
            self._call("upsert",self.client.upsert,self.collection,points=batch,wait=True)

    def delete(self, ids):
        from qdrant_client import models

        ids=list(ids)
        for start in range(0,len(ids),256):
            self._call("delete",self.client.delete,self.collection,
                       points_selector=models.PointIdsList(points=ids[start:start+256]),wait=True)

    def delete_document(self, document_id):
        from qdrant_client import models

        selector=models.FilterSelector(filter=models.Filter(must=[
            models.FieldCondition(key="document_id",match=models.MatchValue(value=int(document_id)))]))
        self._call("delete",self.client.delete,self.collection,points_selector=selector,wait=True)

    def count(self):
        return self._call("count",self.client.count,self.collection,exact=True).count

    def search(self, vector, limit, **filters):
        """Cosine similarity search with exact-match payload filters (kind, category, asset_id, document_id...)."""
        from qdrant_client import models

        conditions=[models.FieldCondition(key=key,match=models.MatchValue(value=value))
                    for key,value in filters.items() if value not in (None,"")]
        response=self._call("search",self.client.query_points,self.collection,query=vector,
                            query_filter=models.Filter(must=conditions) if conditions else None,
                            limit=limit,with_payload=True,with_vectors=False)
        return [(point.score,point.payload or {}) for point in response.points]


_store=None
_store_lock=threading.Lock()


def get_store():
    global _store
    with _store_lock:
        if _store is None:
            _store=QdrantStore.from_env()
        return _store


def set_store(store):
    """Replace the process vector store (tests and tooling)."""
    global _store
    with _store_lock:
        _store=store
