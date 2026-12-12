"""Knowledge retrieval over Qdrant: indexing, incremental sync, filters, model-change safety and re-indexing."""
import pytest

from backend.db import Session


def test_initial_index_and_incremental_sync(indexed):
    from backend.retrieval import sync_index
    assert indexed["entries"]==50 and indexed["embedded"]==50 and indexed["dimensions"]==32
    again=sync_index()
    assert again["embedded"]==0 and again["deleted"]==0


def test_knowledge_search_preserves_citations_and_top_k(indexed):
    from backend.retrieval import search
    with Session() as db:
        rows=search(db,"DNS_TIMEOUT internal names resolver",top_k=3)
    assert len(rows)==3
    assert rows[0]["kind"]=="knowledge" and rows[0]["title"]=="Internal DNS over VPN"
    assert rows[0]["citation"].startswith("DOC-") and " · Runbook · chunk " in rows[0]["citation"]
    assert set(rows[0])>={"id","document_id","title","category","source","text","score","citation"}
    assert not {"entry_sha256","signature","entry_id"}&set(rows[0])
    assert rows==sorted(rows,key=lambda row:row["score"],reverse=True)


def test_category_filter(indexed):
    from backend.retrieval import search
    with Session() as db:
        assert search(db,"VPN",category="Email")==[]
        assert all(row["category"]=="VPN" for row in search(db,"VPN",category="VPN"))


def test_historical_metadata_boost(indexed):
    from backend.retrieval import search
    with Session() as db:
        rows=search(db,"gateway unavailable",kind="historical",asset_id="SYN-011",codes=["GATEWAY_UNREACHABLE"],top_k=5)
    assert rows[0]["metadata_match"]==2 and rows[0]["citation"].startswith("HIST-")
    assert all(row["kind"]=="historical" for row in rows)


def test_document_upload_and_delete_update_the_index(client,indexed,fake_provider):
    from backend.retrieval import search, sync_index
    from backend.vector_store import get_store
    store=get_store()
    before=store.count()
    embedded=len([call for call in fake_provider.calls if call[0]=="document"])
    response=client.post("/api/documents",files={"file":("wifi.md",b"# Wireless\nRoaming between access points drops the VPN tunnel briefly.","text/markdown")},
                         data={"category":"VPN"})
    assert response.status_code==201, response.text
    document_id=response.json()["id"]
    # The upload's background task already embedded exactly the one new chunk.
    assert store.count()==before+1
    assert [call for call in fake_provider.calls if call[0]=="document"][embedded:]==[("document",1)]
    assert sync_index()["embedded"]==0
    with Session() as db:
        assert search(db,"roaming access points",top_k=1)[0]["document_id"]==document_id
    assert client.delete(f"/api/documents/{document_id}").status_code==200
    assert store.count()==before
    with Session() as db:
        assert all(row["document_id"]!=document_id for row in search(db,"roaming access points"))


def test_search_resyncs_when_knowledge_base_changed(client,indexed):
    from backend.db import Historical, VectorIndexState
    from backend.retrieval import manifest, search
    from backend.vector_store import get_store
    with Session.begin() as db:
        db.add(Historical(asset_id="SYN-003",symptoms="Token replay alert",error_code="MFA_EXPIRED",
                          description="Unique zebra keyword",resolution="Fresh MFA"))
    with Session() as db:
        rows=search(db,"unique zebra keyword",kind="historical",top_k=1)
        assert rows[0]["title"]=="Token replay alert"
    with Session() as db:
        assert db.get(VectorIndexState,get_store().collection).digest==manifest(db)[1]


def test_model_change_is_detected_and_requires_full_reindex(client,indexed,monkeypatch):
    from backend import embeddings
    from backend.retrieval import IndexStale, index_status, search, sync_index
    original=embeddings.get_service()
    changed=embeddings.EmbeddingService(embeddings.EmbeddingConfig(provider="gemini",model="different-model",
                                                                   dimensions=32,api_key="k"),
                                        provider=original.provider,cache_backend=original.cache)
    embeddings.set_service(changed)
    try:
        with Session() as db:
            assert index_status(db)=="Stale"
            with pytest.raises(IndexStale):
                search(db,"vpn")
        with pytest.raises(IndexStale):
            sync_index()
        response=client.post("/api/knowledge/reindex")
        assert response.status_code==200 and response.json()["recreated"] is True
        assert response.json()["signature"]=="gemini:different-model:32"
        with Session() as db:
            assert index_status(db)=="Indexed"
    finally:
        embeddings.set_service(original)
        sync_index(recreate=True)


def test_documents_endpoint_reports_index_status(client,indexed):
    from backend.retrieval import sync_index
    sync_index()
    rows=client.get("/api/documents").json()
    assert rows and {row["index_status"] for row in rows}=={"Indexed"}


def test_search_api_errors_are_reported(client,indexed,monkeypatch):
    from backend import retrieval
    from backend.embeddings import EmbeddingError

    def broken(*args,**kwargs):
        raise EmbeddingError("Embedding provider timed out after 4 attempts.")
    monkeypatch.setattr(retrieval,"search",broken)
    import backend.api as api
    monkeypatch.setattr(api,"search",broken)
    response=client.get("/api/knowledge/search",params={"q":"vpn"})
    assert response.status_code==503 and "timed out" in response.json()["detail"]
