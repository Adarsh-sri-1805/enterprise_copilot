"""Optional Upstash Redis cache over the REST API.

The cache is an optimization only. When it is not configured or not reachable every call degrades to a miss, and
the application keeps working. Never store evidence or other records that exist only in the cache.
"""
import logging
import os
import threading
import time

import httpx

logger=logging.getLogger(__name__)


class NullCache:
    enabled=False
    configured=False

    def get(self, key):
        return None

    def mget(self, keys):
        return [None]*len(keys)

    def set(self, key, value, ttl):
        return False

    def mset(self, values, ttl):
        return False

    def delete(self, *keys):
        return 0

    def ping(self):
        return False


class UpstashCache:
    configured=True

    def __init__(self, url, token, prefix="copilot:", timeout=2.0, cooldown=60.0, transport=None):
        self.url=url.rstrip("/")
        self.prefix=prefix
        self.cooldown=cooldown
        self.down_until=0.0
        self.lock=threading.Lock()
        self.client=httpx.Client(timeout=timeout,transport=transport,headers={"Authorization":f"Bearer {token}"})

    @property
    def enabled(self):
        return time.monotonic()>=self.down_until

    def _failed(self, reason):
        with self.lock:
            if self.enabled:
                logger.warning("Upstash Redis unavailable (%s). Continuing without cache for %.0f s.",reason,
                               self.cooldown,extra={"event":"cache.unavailable"})
            self.down_until=time.monotonic()+self.cooldown

    def _send(self, path, payload):
        if not self.enabled:
            return None
        try:
            response=self.client.post(self.url+path,json=payload)
        except httpx.HTTPError as exc:
            self._failed(type(exc).__name__)
            return None
        if response.status_code!=200:
            self._failed(f"HTTP {response.status_code}")
            return None
        try:
            return response.json()
        except ValueError:
            self._failed("unreadable response")
            return None

    def _command(self, *args):
        data=self._send("",list(args))
        if not isinstance(data,dict) or "error" in data:
            if isinstance(data,dict):
                self._failed("command error")
            return None
        return data.get("result")

    def _pipeline(self, commands):
        data=self._send("/pipeline",commands)
        if not isinstance(data,list):
            return None
        return [item.get("result") if isinstance(item,dict) and "error" not in item else None for item in data]

    def get(self, key):
        return self._command("GET",self.prefix+key)

    def mget(self, keys):
        if not keys:
            return []
        result=self._command("MGET",*[self.prefix+key for key in keys])
        return result if isinstance(result,list) and len(result)==len(keys) else [None]*len(keys)

    def set(self, key, value, ttl):
        if ttl<=0:
            return False
        return self._command("SET",self.prefix+key,value,"EX",int(ttl))=="OK"

    def mset(self, values, ttl):
        if ttl<=0 or not values:
            return False
        results=self._pipeline([["SET",self.prefix+key,value,"EX",int(ttl)] for key,value in values.items()])
        return bool(results) and all(item=="OK" for item in results)

    def delete(self, *keys):
        if not keys:
            return 0
        return self._command("DEL",*[self.prefix+key for key in keys]) or 0

    def ping(self):
        return self._command("PING")=="PONG"


_cache=None
_cache_lock=threading.Lock()


def get_cache():
    global _cache
    with _cache_lock:
        if _cache is None:
            url=os.getenv("UPSTASH_REDIS_REST_URL","").strip()
            token=os.getenv("UPSTASH_REDIS_REST_TOKEN","").strip()
            if url and token:
                _cache=UpstashCache(url,token,prefix=os.getenv("CACHE_PREFIX","copilot:"),
                                    timeout=float(os.getenv("CACHE_TIMEOUT_SECONDS","2")))
            else:
                _cache=NullCache()
        return _cache


def set_cache(cache):
    """Replace the process cache (tests and tooling)."""
    global _cache
    with _cache_lock:
        _cache=cache


def ttl(name, default):
    try:
        return max(0,int(os.getenv(name,str(default))))
    except ValueError:
        return default
