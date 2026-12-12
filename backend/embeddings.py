"""Embedding providers for knowledge retrieval.

Production uses an external embedding API (Gemini by default), so the backend does not load PyTorch or model
weights. Documents and queries always go through the same provider, model and dimensionality. Every vector is
validated against the expected dimensionality and L2-normalized before it is stored or searched.
"""
import hashlib
import json
import logging
import math
import os
import random
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass

import httpx

from backend import cache

logger=logging.getLogger(__name__)
DEFAULT_MODELS={"gemini":"gemini-embedding-001","openai":"text-embedding-3-small",
                "local":"sentence-transformers/all-MiniLM-L6-v2"}
DEFAULT_DIMENSIONS={"gemini":768}
RETRYABLE={408,429,500,502,503,504}


class EmbeddingError(RuntimeError):
    pass


@dataclass(frozen=True)
class EmbeddingConfig:
    provider: str
    model: str
    dimensions: int | None
    api_key: str = ""
    base_url: str = ""
    timeout: float = 20.0
    max_retries: int = 3
    batch_size: int = 50
    max_chars: int = 8000

    @property
    def signature(self):
        return f"{self.provider}:{self.model}:{self.dimensions or 'native'}"

    def describe(self):
        return f"{self.provider} · {self.model} · {self.dimensions or 'native'} dimensions"


def _int(name, default):
    value=os.getenv(name,"").strip()
    return int(value) if value else default


def load_config():
    provider=os.getenv("EMBEDDING_PROVIDER","gemini").strip().lower() or "gemini"
    if provider not in DEFAULT_MODELS:
        raise EmbeddingError(f"Unsupported EMBEDDING_PROVIDER '{provider}'. Use gemini, openai or local.")
    model=os.getenv("EMBEDDING_MODEL","").strip() or DEFAULT_MODELS[provider]
    key=os.getenv("EMBEDDING_API_KEY","").strip()
    if not key and provider=="gemini":
        key=os.getenv("GEMINI_API_KEY","").strip()
    return EmbeddingConfig(
        provider=provider,model=model.removeprefix("models/") if provider=="gemini" else model,
        dimensions=_int("EMBEDDING_DIMENSIONS",DEFAULT_DIMENSIONS.get(provider)) or None,
        api_key=key,base_url=os.getenv("EMBEDDING_BASE_URL","").strip().rstrip("/"),
        timeout=float(os.getenv("EMBEDDING_TIMEOUT_SECONDS","20")),max_retries=_int("EMBEDDING_MAX_RETRIES",3),
        batch_size=max(1,min(_int("EMBEDDING_BATCH_SIZE",50),100)),max_chars=_int("EMBEDDING_MAX_CHARS",8000))


class HttpProvider:
    def __init__(self, config, transport=None):
        self.config=config
        self.client=httpx.Client(timeout=config.timeout,transport=transport)

    def post(self, url, body, headers):
        attempts=self.config.max_retries+1
        reason="failed"
        for attempt in range(attempts):
            wait=None
            try:
                response=self.client.post(url,json=body,headers=headers)
            except httpx.TimeoutException:
                reason="timed out"
            except httpx.RequestError:
                reason="could not be reached"
            else:
                if response.status_code==200:
                    try:
                        return response.json()
                    except ValueError:
                        raise EmbeddingError("Embedding provider returned an unreadable response.") from None
                if response.status_code not in RETRYABLE:
                    raise EmbeddingError(f"Embedding provider returned HTTP {response.status_code}. "
                                         "Check EMBEDDING_MODEL, EMBEDDING_DIMENSIONS and the API key.")
                reason=f"returned HTTP {response.status_code}"
                try:
                    wait=float(response.headers.get("retry-after",""))
                except ValueError:
                    wait=None
            if attempt<attempts-1:
                delay=wait if wait is not None else min(0.5*(2**attempt),8)+random.uniform(0,0.25)
                logger.warning("Embedding request %s; retrying in %.1f s",reason,delay,
                               extra={"event":"embedding.retry","provider":self.config.provider})
                time.sleep(min(delay,20))
        raise EmbeddingError(f"Embedding provider {reason} after {attempts} attempts.")


class GeminiProvider(HttpProvider):
    URL="https://generativelanguage.googleapis.com/v1beta/models/{model}:batchEmbedContents"
    TASKS={"document":"RETRIEVAL_DOCUMENT","query":"RETRIEVAL_QUERY"}

    def embed(self, texts, task):
        if not self.config.api_key:
            raise EmbeddingError("Set EMBEDDING_API_KEY (or GEMINI_API_KEY) for Gemini embeddings.")
        extra={"outputDimensionality":self.config.dimensions} if self.config.dimensions else {}
        body={"requests":[{"model":f"models/{self.config.model}","content":{"parts":[{"text":text}]},
                           "taskType":self.TASKS[task],**extra} for text in texts]}
        data=self.post(self.URL.format(model=self.config.model),body,{"x-goog-api-key":self.config.api_key})
        try:
            return [item["values"] for item in data["embeddings"]]
        except (KeyError,TypeError):
            raise EmbeddingError("Gemini returned an unexpected embedding payload.") from None


class OpenAICompatibleProvider(HttpProvider):
    """Any /v1/embeddings API that follows the OpenAI request format (OpenAI, Jina, Mistral, Together, ...)."""

    def embed(self, texts, task):
        if not self.config.api_key:
            raise EmbeddingError("Set EMBEDDING_API_KEY for the OpenAI-compatible embedding provider.")
        base=self.config.base_url or "https://api.openai.com/v1"
        body={"model":self.config.model,"input":texts}
        if self.config.dimensions:
            body["dimensions"]=self.config.dimensions
        data=self.post(base+"/embeddings",body,{"Authorization":f"Bearer {self.config.api_key}"})
        try:
            return [item["embedding"] for item in sorted(data["data"],key=lambda item:item["index"])]
        except (KeyError,TypeError):
            raise EmbeddingError("The embedding provider returned an unexpected payload.") from None


class LocalProvider:
    """Local sentence-transformers for offline development. Requires requirements-local.txt; not for Render."""

    def __init__(self, config):
        self.config=config
        self.model=None
        self.lock=threading.Lock()

    def embed(self, texts, task):
        with self.lock:
            if self.model is None:
                try:
                    from sentence_transformers import SentenceTransformer
                except ImportError:
                    raise EmbeddingError("EMBEDDING_PROVIDER=local needs sentence-transformers "
                                         "(pip install -r requirements-local.txt).") from None
                self.model=SentenceTransformer(self.config.model,device="cpu")
        vectors=self.model.encode(list(texts),normalize_embeddings=True,convert_to_numpy=True,show_progress_bar=False)
        return vectors.tolist()


def make_provider(config, transport=None):
    if config.provider=="gemini":
        return GeminiProvider(config,transport)
    if config.provider=="openai":
        return OpenAICompatibleProvider(config,transport)
    return LocalProvider(config)


class LRU:
    def __init__(self, size):
        self.size=size
        self.items=OrderedDict()
        self.lock=threading.Lock()

    def get(self, key):
        with self.lock:
            value=self.items.get(key)
            if value is not None:
                self.items.move_to_end(key)
            return value

    def put(self, key, value):
        with self.lock:
            self.items[key]=value
            self.items.move_to_end(key)
            while len(self.items)>self.size:
                self.items.popitem(last=False)


def normalize(vector):
    norm=math.sqrt(sum(value*value for value in vector))
    if not norm or not math.isfinite(norm):
        raise EmbeddingError("The embedding provider returned a zero or invalid vector.")
    return [value/norm for value in vector]


class EmbeddingService:
    def __init__(self, config, provider=None, cache_backend=None, memory_size=2048):
        self.config=config
        self.provider=provider or make_provider(config)
        self.cache=cache_backend
        self.memory=LRU(memory_size)
        self.expected=config.dimensions
        self.stats={"provider_calls":0,"memory_hits":0,"cache_hits":0,"embedded":0}

    @property
    def signature(self):
        return self.config.signature

    def describe(self):
        return self.config.describe()

    def _cache(self):
        return self.cache if self.cache is not None else cache.get_cache()

    def key(self, text, task):
        digest=hashlib.sha256(f"{self.signature}\n{task}\n{text}".encode()).hexdigest()
        return f"emb:v1:{digest}"

    def validate(self, vector):
        if not isinstance(vector,list) or not vector or not all(isinstance(v,(int,float)) for v in vector):
            raise EmbeddingError("The embedding provider returned a malformed vector.")
        if self.expected is None:
            self.expected=len(vector)
        if len(vector)!=self.expected:
            raise EmbeddingError(f"Expected {self.expected}-dimensional embeddings but the provider returned "
                                 f"{len(vector)}. Check EMBEDDING_DIMENSIONS for {self.config.model}.")
        return normalize(vector)

    def embed_documents(self, texts):
        return self.embed(texts,"document")

    def embed_query(self, text):
        return self.embed([text],"query")[0]

    def embed(self, texts, task):
        texts=[str(text)[:self.config.max_chars] for text in texts]
        keys=[self.key(text,task) for text in texts]
        vectors=[self.memory.get(key) for key in keys]
        self.stats["memory_hits"]+=sum(vector is not None for vector in vectors)
        missing=[i for i,vector in enumerate(vectors) if vector is None]
        store=self._cache()
        if missing and store.enabled:
            for i,raw in zip(missing,store.mget([keys[i] for i in missing])):
                if raw:
                    try:
                        vectors[i]=self.validate(json.loads(raw))
                    except (ValueError,EmbeddingError):
                        continue
                    self.memory.put(keys[i],vectors[i])
                    self.stats["cache_hits"]+=1
        pending=[i for i,vector in enumerate(vectors) if vector is None]
        for start in range(0,len(pending),self.config.batch_size):
            batch=pending[start:start+self.config.batch_size]
            raw=self.provider.embed([texts[i] for i in batch],task)
            self.stats["provider_calls"]+=1
            if not isinstance(raw,list) or len(raw)!=len(batch):
                raise EmbeddingError("The embedding provider returned a different number of vectors than requested.")
            fresh={}
            for i,vector in zip(batch,raw):
                vectors[i]=self.validate([float(value) for value in vector])
                self.memory.put(keys[i],vectors[i])
                fresh[keys[i]]=json.dumps([round(value,7) for value in vectors[i]])
            self.stats["embedded"]+=len(batch)
            if store.enabled:
                store.mset(fresh,cache.ttl("EMBEDDING_CACHE_TTL_SECONDS",604800))
        return vectors

    def dimensions(self):
        if self.expected is None:
            self.probe()
        return self.expected

    def probe(self):
        """Call the provider once (bypassing caches) and confirm the real output dimensionality."""
        raw=self.provider.embed(["dimension probe"],"query")
        if not raw or not isinstance(raw[0],list):
            raise EmbeddingError("The embedding provider returned no vector for the dimension probe.")
        actual=len(raw[0])
        if self.config.dimensions and actual!=self.config.dimensions:
            raise EmbeddingError(f"{self.config.model} returned {actual} dimensions but EMBEDDING_DIMENSIONS is "
                                 f"{self.config.dimensions}.")
        self.expected=actual
        return actual


_service=None
_service_lock=threading.Lock()


def get_service():
    global _service
    with _service_lock:
        if _service is None:
            _service=EmbeddingService(load_config())
        return _service


def set_service(service):
    """Replace the process embedding service (tests and tooling)."""
    global _service
    with _service_lock:
        _service=service
