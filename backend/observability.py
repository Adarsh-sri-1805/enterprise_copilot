"""Structured logging to stdout (collected by Render), secret redaction and optional Sentry."""
import contextvars
import json
import logging
import os
import re
import sys
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone

_context=contextvars.ContextVar("log_context",default={})
logger=logging.getLogger("backend.http")

# Fields copied from `extra={...}` into every JSON line when present.
FIELDS=("event","investigation_id","incident_id","agent","mode","status","duration_ms","method","path",
        "request_id","error_type","provider","model","entries","embedded","deleted","collection")
SECRET_PATTERNS=(
    (re.compile(r"AIza[0-9A-Za-z_\-]{30,}"),"[redacted-key]"),
    (re.compile(r"gsk_[0-9A-Za-z]{16,}"),"[redacted-key]"),
    (re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=\-]{8,}"),r"\1 [redacted]"),
    (re.compile(r"(?i)((?:api[_-]?key|access[_-]?token|token|password|passwd|secret|authorization|dsn)"
                r"[\"']?\s*[=:]\s*[\"']?)[^\s,;&\"'}]+"),r"\1[redacted]"),
    (re.compile(r"(?i)([a-z][a-z0-9+.\-]*://[^:/\s@]+:)[^@\s/]+@"),r"\1[redacted]@"),
)
SECRET_ENV=re.compile(r"(?i)(KEY|TOKEN|SECRET|PASSWORD|DSN|DATABASE_URL)")


def _secret_values():
    values=[]
    for name,value in os.environ.items():
        value=value.strip()
        if SECRET_ENV.search(name) and len(value)>=8:
            values.append(value)
            if "://" in value and "@" in value:
                # Also mask the password component of connection URLs on its own.
                credentials=value.split("://",1)[1].split("@",1)[0]
                if ":" in credentials and len(credentials.split(":",1)[1])>=4:
                    values.append(credentials.split(":",1)[1])
    return sorted(set(values),key=len,reverse=True)


def redact(value):
    text=str(value)
    for secret in _secret_values():
        if secret in text:
            text=text.replace(secret,"[redacted]")
    for pattern,replacement in SECRET_PATTERNS:
        text=pattern.sub(replacement,text)
    return text


@contextmanager
def log_context(**values):
    token=_context.set({**_context.get(),**{k:v for k,v in values.items() if v is not None}})
    try:
        yield
    finally:
        _context.reset(token)


def current_context():
    return dict(_context.get())


class JsonFormatter(logging.Formatter):
    def format(self, record):
        data={"timestamp":datetime.fromtimestamp(record.created,timezone.utc).isoformat(timespec="milliseconds"),
              "level":record.levelname,"logger":record.name,"message":redact(record.getMessage())}
        data.update(_context.get())
        for key in FIELDS:
            if hasattr(record,key):
                data[key]=getattr(record,key)
        if record.exc_info and record.exc_info[0]:
            data["error_type"]=record.exc_info[0].__name__
            data["error"]=redact(record.exc_info[1])[:500]
            if os.getenv("LOG_STACKTRACES","true").lower()!="false":
                data["stack"]=redact(self.formatException(record.exc_info))[-4000:]
        return json.dumps(data,default=str,ensure_ascii=False)


class TextFormatter(logging.Formatter):
    def format(self, record):
        context={**_context.get(),**{key:getattr(record,key) for key in FIELDS if hasattr(record,key) and key!="event"}}
        suffix=(" "+" ".join(f"{k}={v}" for k,v in context.items())) if context else ""
        return redact(super().format(record)+suffix)


def configure_logging():
    level=os.getenv("LOG_LEVEL","INFO").upper()
    handler=logging.StreamHandler(sys.stdout)
    if os.getenv("LOG_FORMAT","json").lower()=="text":
        handler.setFormatter(TextFormatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    else:
        handler.setFormatter(JsonFormatter())
    root=logging.getLogger()
    root.handlers[:]=[handler]
    root.setLevel(level)
    for name in ("uvicorn","uvicorn.error"):
        logging.getLogger(name).handlers[:]=[]
        logging.getLogger(name).propagate=True
    # Requests are logged by RequestLogMiddleware without query strings (which may hold an access token).
    logging.getLogger("uvicorn.access").disabled=True
    for name in ("httpx","httpcore","urllib3","hpack","LiteLLM","chromadb","opentelemetry"):
        logging.getLogger(name).setLevel(logging.WARNING)


def _scrub(value):
    if isinstance(value,str):
        return redact(value)
    if isinstance(value,dict):
        return {k:_scrub(v) for k,v in value.items()}
    if isinstance(value,list):
        return [_scrub(v) for v in value]
    return value


def _before_send(event, hint):
    request=event.get("request") or {}
    request.pop("cookies",None)
    request.pop("query_string",None)
    headers=request.get("headers")
    if isinstance(headers,dict):
        for name in list(headers):
            if name.lower() in ("authorization","cookie","x-api-key"):
                headers[name]="[redacted]"
    return _scrub(event)


def init_sentry():
    dsn=os.getenv("SENTRY_DSN","").strip()
    if not dsn:
        return False
    try:
        import sentry_sdk
    except ImportError:
        logging.getLogger(__name__).warning("SENTRY_DSN is set but sentry-sdk is not installed.")
        return False
    sentry_sdk.init(dsn=dsn,environment=os.getenv("SENTRY_ENVIRONMENT") or os.getenv("APP_ENV","production"),
                    traces_sample_rate=float(os.getenv("SENTRY_TRACES_SAMPLE_RATE","0")),
                    send_default_pii=False,max_request_body_size="never",before_send=_before_send)
    logging.getLogger(__name__).info("Sentry error reporting enabled",extra={"event":"sentry.enabled"})
    return True


class RequestLogMiddleware:
    """Pure ASGI request logging, so streaming (SSE) responses are not buffered."""

    def __init__(self, app):
        self.app=app

    async def __call__(self, scope, receive, send):
        if scope["type"]!="http":
            return await self.app(scope,receive,send)
        started=time.perf_counter()
        status={"code":500}
        request_id=uuid.uuid4().hex[:12]

        async def send_with_id(message):
            if message["type"]=="http.response.start":
                status["code"]=message["status"]
                message.setdefault("headers",[]).append((b"x-request-id",request_id.encode()))
            await send(message)

        with log_context(request_id=request_id):
            try:
                await self.app(scope,receive,send_with_id)
            except Exception:
                logger.exception("Unhandled request error",extra={"event":"http.error","method":scope["method"],
                                                                     "path":scope["path"]})
                raise
            finally:
                path=scope["path"]
                level=logging.DEBUG if path=="/api/health" else logging.INFO
                logger.log(level,"%s %s %s",scope["method"],path,status["code"],
                           extra={"event":"http.request","method":scope["method"],"path":path,"status":status["code"],
                                  "duration_ms":round((time.perf_counter()-started)*1000,1)})
