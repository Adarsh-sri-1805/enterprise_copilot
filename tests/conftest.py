"""Test configuration. Tests use mock services unless a test is explicitly marked as a cloud integration test.

The environment is set before any backend module is imported, so the developer's .env (real keys, real cloud
services) is never used by the mock tests. python-dotenv does not override variables that are already set.
"""
import hashlib
import os
import re
import sys
import tempfile
import time
from pathlib import Path

import pytest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
TMP=Path(tempfile.mkdtemp(prefix="copilot-tests-"))
TEST_ENV={
    # TEST_DATABASE_URL runs the whole suite against a MySQL-protocol server (MySQL 8 / TiDB).
    "DATABASE_URL":os.environ.get("TEST_DATABASE_URL",""),"WORKBENCH_DB":str(TMP/"workbench-test.sqlite3"),
    "QDRANT_URL":":memory:","QDRANT_API_KEY":"","QDRANT_COLLECTION_NAME":"test_knowledge",
    "EMBEDDING_PROVIDER":"gemini","EMBEDDING_API_KEY":"test-embedding-key","EMBEDDING_MODEL":"gemini-embedding-001",
    "EMBEDDING_DIMENSIONS":"32","EMBEDDING_BASE_URL":"",
    "GEMINI_API_KEY":"","GROQ_API_KEY":"","COPILOT_PROVIDER":"offline","GEMINI_MODEL":"","GROQ_MODEL":"",
    "UPSTASH_REDIS_REST_URL":"","UPSTASH_REDIS_REST_TOKEN":"",
    "APP_PASSWORD":"","APP_USERNAME":"","APP_SECRET_KEY":"",
    "CORS_ORIGINS":"https://frontend.example","CORS_ORIGIN_REGEX":"",
    "SENTRY_DSN":"","LOG_FORMAT":"text","LOG_LEVEL":"INFO",
    "INDEX_ON_STARTUP":"false","PRELOAD_AGENT_RUNTIME":"false",
    "RUN_HEARTBEAT_SECONDS":"3600","MAX_CONCURRENT_INVESTIGATIONS":"2",
    "CREWAI_DISABLE_TELEMETRY":"true","CREWAI_TRACING_ENABLED":"false","OTEL_SDK_DISABLED":"true",
    "CREWAI_STORAGE_DIR":str(TMP/"crewai"),
}
# Values from the real .env, captured before overriding, for opt-in cloud integration tests.
from dotenv import dotenv_values  # noqa: E402

# Same precedence as the app: root .env wins over backend/.env.
REAL_ENV={**dotenv_values(ROOT/"backend"/".env"),**{k:v for k,v in dotenv_values(ROOT/".env").items() if v},
          **{k:v for k,v in os.environ.items() if k.startswith("CLOUD_TEST_")}}
os.environ.update(TEST_ENV)


class FakeEmbeddingProvider:
    """Deterministic bag-of-words hashing: texts sharing words get similar vectors. No network."""

    def __init__(self, dimensions=32):
        self.dimensions=dimensions
        self.calls=[]

    def embed(self, texts, task):
        self.calls.append((task,len(texts)))
        vectors=[]
        for text in texts:
            vector=[0.0]*self.dimensions
            for word in re.findall(r"[a-z0-9_]+",text.lower()):
                vector[int(hashlib.md5(word.encode()).hexdigest(),16)%self.dimensions]+=1.0
            vector[0]+=0.01
            vectors.append(vector)
        return vectors


@pytest.fixture(scope="session")
def fake_provider():
    return FakeEmbeddingProvider(32)


@pytest.fixture(scope="session",autouse=True)
def isolated_services(fake_provider):
    from qdrant_client import QdrantClient

    from backend import cache, embeddings, vector_store
    cache.set_cache(cache.NullCache())
    embeddings.set_service(embeddings.EmbeddingService(embeddings.load_config(),provider=fake_provider,
                                                       cache_backend=cache.NullCache()))
    vector_store.set_store(vector_store.QdrantStore(QdrantClient(location=":memory:"),"test_knowledge",
                                                    local=True,location="memory"))
    yield


@pytest.fixture(scope="session")
def client(isolated_services):
    from fastapi.testclient import TestClient

    from backend.api import app
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture(scope="session")
def indexed(client):
    from backend.retrieval import sync_index
    return sync_index()


def wait_for(predicate, timeout=120, interval=0.25):
    deadline=time.monotonic()+timeout
    while time.monotonic()<deadline:
        value=predicate()
        if value:
            return value
        time.sleep(interval)
    raise AssertionError("Timed out waiting for condition")
