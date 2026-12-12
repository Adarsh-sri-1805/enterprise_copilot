"""Real cloud integration tests. Nothing here is mocked, and every test is skipped unless RUN_CLOUD_TESTS=1.

Credentials come from the project .env (GEMINI_API_KEY, DATABASE_URL, QDRANT_URL, QDRANT_API_KEY,
UPSTASH_REDIS_REST_URL, UPSTASH_REDIS_REST_TOKEN). CLOUD_TEST_<NAME> environment variables take precedence.
A test whose credential is missing is skipped with the reason, so a skip never counts as a pass.

Side effects stay contained:
* Gemini: a handful of embedding requests.
* TiDB/MySQL: SELECT statements plus a TEMPORARY table, which disappears when the connection closes.
* Qdrant: a collection named copilot_it_<random>, deleted at the end of the test.
* Upstash: one key with a 60-second TTL, deleted at the end of the test.

PowerShell:
    $env:RUN_CLOUD_TESTS="1"; .\\.venv\\Scripts\\python.exe -m pytest tests\\test_cloud_integration.py -v -rs
"""
import math
import os
import uuid

import pytest

from tests.conftest import REAL_ENV

pytestmark=pytest.mark.skipif(os.environ.get("RUN_CLOUD_TESTS")!="1",
                              reason="real cloud test: set RUN_CLOUD_TESTS=1 to run")


def real(name):
    return (REAL_ENV.get(f"CLOUD_TEST_{name}") or REAL_ENV.get(name) or "").strip()


def need(*names):
    missing=[name for name in names if not real(name)]
    if missing:
        pytest.skip(f"credential not provided: {', '.join(missing)}")
    return [real(name) for name in names]


def cosine(a, b):
    return sum(x*y for x,y in zip(a,b))/(math.sqrt(sum(x*x for x in a))*math.sqrt(sum(y*y for y in b)))


def test_gemini_embeddings_real(monkeypatch):
    from backend.cache import NullCache
    from backend.embeddings import EmbeddingService, load_config
    key=real("EMBEDDING_API_KEY") or need("GEMINI_API_KEY")[0]
    for name,value in {"EMBEDDING_PROVIDER":"gemini","EMBEDDING_MODEL":"gemini-embedding-001",
                       "EMBEDDING_DIMENSIONS":"768","EMBEDDING_API_KEY":key,"EMBEDDING_BASE_URL":""}.items():
        monkeypatch.setenv(name,value)
    service=EmbeddingService(load_config(),cache_backend=NullCache())
    assert service.probe()==768
    documents=service.embed_documents(["VPN tunnel disconnects right after the MFA push is approved",
                                       "The office printer on floor 3 is out of toner"])
    query=service.embed_query("vpn drops after multi-factor authentication")
    assert all(len(vector)==768 for vector in documents+[query])
    assert abs(math.sqrt(sum(x*x for x in query))-1.0)<1e-6  # normalized client-side
    assert cosine(query,documents[0])>cosine(query,documents[1])
    calls=service.stats["provider_calls"]
    service.embed_query("vpn drops after multi-factor authentication")
    assert service.stats["provider_calls"]==calls  # served from the in-process cache


def test_tidb_or_mysql_real(monkeypatch):
    from sqlalchemy import create_engine, text

    from backend.db import database_url, engine_options
    raw=need("DATABASE_URL")[0]
    monkeypatch.setenv("DATABASE_URL",raw)
    url=database_url()
    if url.get_backend_name()!="mysql":
        pytest.skip("DATABASE_URL is not a MySQL/TiDB URL")
    engine=create_engine(url,**engine_options(url))
    try:
        with engine.connect() as connection:
            version=connection.execute(text("SELECT VERSION()")).scalar()
            assert version
            if url.host not in ("localhost","127.0.0.1"):
                cipher=connection.execute(text("SHOW STATUS LIKE 'Ssl_cipher'")).all()
                assert cipher and cipher[0][1], "connection is not encrypted"
            connection.execute(text("CREATE TEMPORARY TABLE copilot_it_probe (id BIGINT PRIMARY KEY AUTO_INCREMENT, "
                                    "body LONGTEXT NOT NULL) DEFAULT CHARSET=utf8mb4"))
            connection.execute(text("INSERT INTO copilot_it_probe (body) VALUES (:body)"),{"body":"नमस्ते ✓ "+"x"*70000})
            assert connection.execute(text("SELECT CHAR_LENGTH(body) FROM copilot_it_probe")).scalar()==70009
            connection.execute(text("DROP TEMPORARY TABLE copilot_it_probe"))
    finally:
        engine.dispose()


def test_qdrant_cloud_real():
    from qdrant_client import QdrantClient

    from backend.vector_store import QdrantStore, point_id
    url,key=need("QDRANT_URL","QDRANT_API_KEY")
    client=QdrantClient(url=url,api_key=key,timeout=20,prefer_grpc=False)
    store=QdrantStore(client,f"copilot_it_{uuid.uuid4().hex[:12]}",location="cloud")
    try:
        store.validate_connection()
        store.ensure_collection(4)
        store.upsert([(point_id("knowledge",1),[1.0,0.0,0.0,0.0],{"kind":"knowledge","entry_id":1}),
                      (point_id("historical",2),[0.0,1.0,0.0,0.0],{"kind":"historical","entry_id":2})])
        assert store.count()==2
        assert store.vector_size()==4
        hits=store.search([0.9,0.1,0.0,0.0],limit=1,kind="knowledge")
        assert hits and hits[0][1]["entry_id"]==1
    finally:
        client.delete_collection(store.collection)  # only the collection this test created


def test_upstash_redis_real():
    from backend.cache import UpstashCache
    url,token=need("UPSTASH_REDIS_REST_URL","UPSTASH_REDIS_REST_TOKEN")
    cache=UpstashCache(url,token,prefix=f"copilot-it:{uuid.uuid4().hex[:8]}:")
    try:
        assert cache.ping()
        assert cache.set("probe",'{"ok": true}',60)
        assert cache.get("probe")=='{"ok": true}'
        assert cache.mget(["probe","missing"])==['{"ok": true}',None]
        assert cache.mset({"a":"1","b":"2"},60) and cache.mget(["a","b"])==["1","2"]
    finally:
        cache.delete("probe","a","b")
