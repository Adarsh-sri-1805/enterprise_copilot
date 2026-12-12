"""Qdrant service: collection creation, insertion, retrieval, metadata filtering and deletion (in-memory Qdrant)."""
import pytest
from qdrant_client import QdrantClient

from backend.vector_store import DimensionMismatch, QdrantStore, point_id


@pytest.fixture()
def store():
    return QdrantStore(QdrantClient(location=":memory:"),"unit_test",local=True,location="memory")


def unit(*values):
    return list(values)


def test_collection_creation_and_dimension_check(store):
    assert store.exists() is False
    assert store.ensure_collection(3) is True
    assert store.exists() and store.vector_size()==3
    assert store.ensure_collection(3) is False
    with pytest.raises(DimensionMismatch):
        store.ensure_collection(4)
    store.recreate(4)
    assert store.vector_size()==4


def test_insert_search_filter_and_delete(store):
    store.ensure_collection(3)
    points=[
        (point_id("knowledge",1),unit(1,0,0),{"kind":"knowledge","id":1,"document_id":7,"category":"VPN","signature":"s","entry_sha256":"a"}),
        (point_id("knowledge",2),unit(0.9,0.1,0),{"kind":"knowledge","id":2,"document_id":8,"category":"Email","signature":"s","entry_sha256":"b"}),
        (point_id("historical",1),unit(1,0,0.1),{"kind":"historical","id":1,"asset_id":"SYN-001","code":"DNS_TIMEOUT","signature":"s","entry_sha256":"c"}),
    ]
    store.upsert(points)
    assert store.count()==3
    hits=store.search(unit(1,0,0),5,kind="knowledge")
    assert [payload["id"] for _,payload in hits]==[1,2]
    assert hits[0][0]==pytest.approx(1.0,abs=1e-6)
    assert [p["id"] for _,p in store.search(unit(1,0,0),5,kind="knowledge",category="Email")]==[2]
    assert [p["kind"] for _,p in store.search(unit(1,0,0),5,kind="historical",asset_id="SYN-001")]==["historical"]
    assert store.existing()[point_id("knowledge",1)]==("a","s")
    store.delete_document(7)
    assert store.count()==2
    store.delete([point_id("knowledge",2)])
    assert set(store.existing())=={point_id("historical",1)}


def test_point_ids_are_stable():
    assert point_id("knowledge",5)==point_id("knowledge",5)
    assert point_id("knowledge",5)!=point_id("historical",5)


def test_qdrant_errors_are_wrapped(store):
    from backend.vector_store import VectorStoreError
    with pytest.raises(VectorStoreError):
        store.search([1.0,0.0,0.0],3,kind="knowledge")  # Collection does not exist.
