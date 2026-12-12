"""Embedding providers (mocked HTTP), dimension validation, retries, and the Upstash Redis cache layer."""
import json
import math

import httpx
import pytest

from backend import cache as cache_module
from backend import embeddings
from backend.embeddings import EmbeddingConfig, EmbeddingError, EmbeddingService, GeminiProvider


def gemini_config(dims=4, retries=2):
    return EmbeddingConfig(provider="gemini",model="gemini-embedding-001",dimensions=dims,api_key="k",
                           timeout=1,max_retries=retries,batch_size=2)


def gemini_transport(requests, dims=4, statuses=()):
    statuses=list(statuses)

    def handle(request):
        requests.append(request)
        if statuses:
            status=statuses.pop(0)
            if status!=200:
                return httpx.Response(status,headers={"retry-after":"0"},json={"error":{"message":"busy"}})
        body=json.loads(request.content)
        vectors=[{"values":[float(i+1)]+[0.5]*(dims-1)} for i,_ in enumerate(body["requests"])]
        return httpx.Response(200,json={"embeddings":vectors})
    return httpx.MockTransport(handle)


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr(embeddings.time,"sleep",lambda seconds:None)


def test_gemini_document_and_query_requests():
    requests=[]
    service=EmbeddingService(gemini_config(),GeminiProvider(gemini_config(),gemini_transport(requests)),
                             cache_backend=cache_module.NullCache())
    documents=service.embed_documents(["a","b","c"])
    query=service.embed_query("q")
    assert len(requests)==3  # Batches of two documents, then the query.
    first=json.loads(requests[0].content)
    assert requests[0].url.path.endswith("/models/gemini-embedding-001:batchEmbedContents")
    assert requests[0].headers["x-goog-api-key"]=="k"
    assert first["requests"][0]["taskType"]=="RETRIEVAL_DOCUMENT"
    assert first["requests"][0]["outputDimensionality"]==4
    assert json.loads(requests[2].content)["requests"][0]["taskType"]=="RETRIEVAL_QUERY"
    for vector in documents+[query]:
        assert len(vector)==4 and math.isclose(math.sqrt(sum(v*v for v in vector)),1.0,rel_tol=1e-9)


def test_dimension_validation():
    requests=[]
    config=gemini_config(dims=8)
    service=EmbeddingService(config,GeminiProvider(config,gemini_transport(requests,dims=4)),
                             cache_backend=cache_module.NullCache())
    with pytest.raises(EmbeddingError,match="Expected 8-dimensional"):
        service.embed_query("x")
    with pytest.raises(EmbeddingError,match="returned 4 dimensions"):
        service.probe()


def test_probe_reports_actual_dimensions():
    config=EmbeddingConfig(provider="gemini",model="m",dimensions=None,api_key="k",max_retries=0)
    service=EmbeddingService(config,GeminiProvider(config,gemini_transport([],dims=6)),cache_backend=cache_module.NullCache())
    assert service.probe()==6 and service.dimensions()==6


def test_retry_on_rate_limit_then_success():
    requests=[]
    config=gemini_config()
    service=EmbeddingService(config,GeminiProvider(config,gemini_transport(requests,statuses=[429,503,200])),
                             cache_backend=cache_module.NullCache())
    assert len(service.embed_query("retry"))==4
    assert len(requests)==3


def test_non_retryable_error_and_exhausted_retries():
    config=gemini_config(retries=1)
    bad=EmbeddingService(config,GeminiProvider(config,gemini_transport([],statuses=[400])),cache_backend=cache_module.NullCache())
    with pytest.raises(EmbeddingError,match="HTTP 400"):
        bad.embed_query("x")
    busy=EmbeddingService(config,GeminiProvider(config,gemini_transport([],statuses=[503,503])),cache_backend=cache_module.NullCache())
    with pytest.raises(EmbeddingError,match="after 2 attempts"):
        busy.embed_query("x")


def test_timeout_is_retried_and_reported():
    calls=[]

    def handle(request):
        calls.append(1)
        raise httpx.ReadTimeout("slow",request=request)
    config=gemini_config(retries=2)
    service=EmbeddingService(config,GeminiProvider(config,httpx.MockTransport(handle)),cache_backend=cache_module.NullCache())
    with pytest.raises(EmbeddingError,match="timed out after 3 attempts"):
        service.embed_query("x")
    assert len(calls)==3


def test_missing_api_key_is_reported():
    config=EmbeddingConfig(provider="gemini",model="m",dimensions=4,api_key="")
    with pytest.raises(EmbeddingError,match="EMBEDDING_API_KEY"):
        EmbeddingService(config,cache_backend=cache_module.NullCache()).embed_query("x")


def test_openai_compatible_provider():
    seen=[]

    def handle(request):
        seen.append(json.loads(request.content))
        assert request.headers["authorization"]=="Bearer k"
        return httpx.Response(200,json={"data":[{"index":1,"embedding":[0,1,0]},{"index":0,"embedding":[1,0,0]}]})
    config=EmbeddingConfig(provider="openai",model="text-embedding-3-small",dimensions=3,api_key="k",
                           base_url="https://embeddings.example/v1")
    provider=embeddings.OpenAICompatibleProvider(config,httpx.MockTransport(handle))
    vectors=EmbeddingService(config,provider,cache_backend=cache_module.NullCache()).embed_documents(["a","b"])
    assert vectors==[[1.0,0.0,0.0],[0.0,1.0,0.0]] and seen[0]["dimensions"]==3


class FakeUpstash:
    """Minimal Upstash REST server: single commands and /pipeline."""

    def __init__(self):
        self.data={}
        self.requests=[]
        self.down=False

    def run(self, command):
        name=command[0].upper()
        if name=="SET":
            self.data[command[1]]=command[2]
            return "OK"
        if name=="GET":
            return self.data.get(command[1])
        if name=="MGET":
            return [self.data.get(key) for key in command[1:]]
        if name=="DEL":
            return sum(self.data.pop(key,None) is not None for key in command[1:])
        if name=="PING":
            return "PONG"
        return None

    def transport(self):
        def handle(request):
            self.requests.append(request)
            if self.down:
                raise httpx.ConnectError("down",request=request)
            assert request.headers["authorization"]=="Bearer token"
            body=json.loads(request.content)
            if request.url.path.endswith("/pipeline"):
                return httpx.Response(200,json=[{"result":self.run(command)} for command in body])
            return httpx.Response(200,json={"result":self.run(body)})
        return httpx.MockTransport(handle)


def test_upstash_cache_commands_and_prefix():
    server=FakeUpstash()
    redis=cache_module.UpstashCache("https://redis.example","token",prefix="t:",transport=server.transport())
    assert redis.ping()
    assert redis.set("a","1",60)
    assert redis.get("a")=="1" and "t:a" in server.data
    assert redis.mset({"b":"2","c":"3"},60)
    assert redis.mget(["a","b","missing"])==["1","2",None]
    assert redis.delete("a")==1
    assert redis.set("x","1",0) is False  # TTL 0 disables caching.


def test_upstash_failure_falls_back_without_errors():
    server=FakeUpstash()
    redis=cache_module.UpstashCache("https://redis.example","token",transport=server.transport(),cooldown=60)
    server.down=True
    assert redis.get("a") is None
    assert redis.enabled is False
    count=len(server.requests)
    assert redis.mget(["a","b"])==[None,None]
    assert len(server.requests)==count  # Cooldown: no further network calls.


def test_embedding_cache_memory_and_redis():
    server=FakeUpstash()
    redis=cache_module.UpstashCache("https://redis.example","token",transport=server.transport())
    requests=[]
    config=gemini_config()
    first=EmbeddingService(config,GeminiProvider(config,gemini_transport(requests)),cache_backend=redis)
    vector=first.embed_query("cached text")
    first.embed_query("cached text")
    assert len(requests)==1 and first.stats["memory_hits"]==1
    second=EmbeddingService(config,GeminiProvider(config,gemini_transport(requests)),cache_backend=redis)
    assert second.embed_query("cached text")==pytest.approx(vector,abs=1e-6)
    assert len(requests)==1 and second.stats["cache_hits"]==1
    other=EmbeddingService(EmbeddingConfig(**{**config.__dict__,"dimensions":4,"model":"other-model"}),
                           GeminiProvider(config,gemini_transport(requests)),cache_backend=redis)
    other.embed_query("cached text")
    assert len(requests)==2  # A different model never reuses cached vectors.


def test_load_config_defaults(monkeypatch):
    monkeypatch.setenv("EMBEDDING_PROVIDER","gemini")
    monkeypatch.setenv("EMBEDDING_MODEL","")
    monkeypatch.setenv("EMBEDDING_DIMENSIONS","")
    monkeypatch.setenv("EMBEDDING_API_KEY","")
    monkeypatch.setenv("GEMINI_API_KEY","from-gemini")
    config=embeddings.load_config()
    assert (config.model,config.dimensions,config.api_key)==("gemini-embedding-001",768,"from-gemini")
    monkeypatch.setenv("EMBEDDING_PROVIDER","nope")
    with pytest.raises(EmbeddingError):
        embeddings.load_config()
