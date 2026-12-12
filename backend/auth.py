"""Optional shared-password access control for internet-facing deployments.

Enabled when APP_PASSWORD is set. Accepted credentials:
* HTTP Basic (user APP_USERNAME, default "admin"): same-origin hosting, where the browser shows its login prompt.
* A signed, expiring access token from POST /api/auth/token, sent as "Authorization: Bearer <token>". This is how
  the separately hosted frontend (Vercel) authenticates against the backend (Render).
* For EventSource streams and download links, which cannot send headers: a short-lived ticket from
  POST /api/auth/ticket (authenticated as above), passed as `?ticket=`. A ticket is valid for TICKET_TTL seconds,
  only for the one path it was issued for, and only on the few GET paths in TICKET_PATHS. The long-lived token is
  never accepted in a URL. Request logs never include query strings.
"""
import base64
import hashlib
import hmac
import logging
import os
import re
import secrets
import time
from urllib.parse import parse_qs

from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

logger=logging.getLogger(__name__)
OPEN_PATHS={"/api/health","/api/auth/token","/api/auth/status"}
router=APIRouter(prefix="/api/auth")
TICKET_TTL=60
# GET paths that may be opened with a query ticket (browsers cannot attach headers to these requests).
TICKET_PATHS=re.compile(r"^/api/(?:conversations/\d+/events|incidents/\d+/report|evidence/artifacts/\d+/download"
                        r"|documents/\d+)$")


def password():
    return os.getenv("APP_PASSWORD","")


def username():
    return os.getenv("APP_USERNAME","").strip() or "admin"


def token_ttl():
    return int(float(os.getenv("APP_TOKEN_TTL_HOURS","12"))*3600)


def _key():
    secret=os.getenv("APP_SECRET_KEY","").strip() or password()
    # Changing APP_PASSWORD (or APP_SECRET_KEY) invalidates every issued token.
    return hashlib.sha256(("enterprise-copilot-token:"+secret).encode()).digest()


def _sign(message):
    return base64.urlsafe_b64encode(hmac.new(_key(),message.encode(),hashlib.sha256).digest()).decode().rstrip("=")


def issue_token(now=None):
    expires=int((now or time.time())+token_ttl())
    message=f"v1.{expires}"
    return f"{message}.{_sign(message)}",expires


def valid_token(token, now=None):
    try:
        version,expires,signature=token.split(".")
        if version!="v1" or int(expires)<(now or time.time()):
            return False
    except (ValueError,AttributeError):
        return False
    return hmac.compare_digest(signature,_sign(f"{version}.{expires}"))


def issue_ticket(path, now=None):
    if not TICKET_PATHS.fullmatch(path):
        raise ValueError("Tickets are only issued for event streams and downloads.")
    expires=int((now or time.time())+TICKET_TTL)
    return f"t1.{expires}.{_sign(f't1.{expires}.{path}')}",expires


def valid_ticket(ticket, path, now=None):
    if not TICKET_PATHS.fullmatch(path):
        return False
    try:
        version,expires,signature=ticket.split(".")
        if version!="t1" or int(expires)<(now or time.time()) or int(expires)>(now or time.time())+TICKET_TTL+5:
            return False
    except (ValueError,AttributeError):
        return False
    return hmac.compare_digest(signature,_sign(f"t1.{expires}.{path}"))


def valid_basic(token):
    try:
        supplied=base64.b64decode(token,validate=True)
    except ValueError:
        return False
    return secrets.compare_digest(supplied,f"{username()}:{password()}".encode())


class AccessGate:
    """Plain ASGI middleware so streaming (SSE) responses are not buffered."""

    def __init__(self, app):
        self.app=app

    async def __call__(self, scope, receive, send):
        if scope["type"]!="http" or not password() or scope["method"]=="OPTIONS" or scope["path"] in OPEN_PATHS \
                or self.allowed(scope):
            return await self.app(scope,receive,send)
        headers=dict(scope["headers"])
        response_headers={}
        # Only challenge requests the browser can answer with its own login prompt: page loads and same-origin
        # requests. Cross-origin API calls get a plain 401 so the frontend can show its sign-in form instead.
        if not scope["path"].startswith("/api/") or b"origin" not in headers:
            response_headers["WWW-Authenticate"]='Basic realm="Enterprise IT Copilot"'
        denied=JSONResponse({"detail":"Authentication required."},status_code=401,headers=response_headers)
        await denied(scope,receive,send)

    def allowed(self, scope):
        scheme,_,credential=dict(scope["headers"]).get(b"authorization",b"").partition(b" ")
        scheme=scheme.lower()
        if scheme==b"basic":
            return valid_basic(credential)
        if scheme==b"bearer":
            return valid_token(credential.decode(errors="ignore"))
        if scope["method"]=="GET":
            query=parse_qs(scope.get("query_string",b"").decode(errors="ignore"))
            ticket=query.get("ticket",[None])[0]
            return bool(ticket) and valid_ticket(ticket,scope["path"])
        return False


class Login(BaseModel):
    password: str=Field(min_length=1,max_length=500)
    username: str | None=Field(None,max_length=120)


@router.get("/status")
def status():
    return {"auth_required":bool(password())}


@router.post("/token")
def create_token(login: Login):
    if not password():
        return {"auth_required":False,"token":None,"expires":None}
    user_ok=secrets.compare_digest((login.username or username()).encode(),username().encode())
    if not (user_ok and secrets.compare_digest(login.password.encode(),password().encode())):
        time.sleep(0.5)  # Slow down password guessing.
        logger.warning("Rejected sign-in attempt",extra={"event":"auth.rejected"})
        raise HTTPException(401,"Incorrect password.")
    token,expires=issue_token()
    return {"auth_required":True,"token":token,"expires":expires}


class TicketRequest(BaseModel):
    path: str=Field(min_length=1,max_length=200)


@router.post("/ticket")
def create_ticket(request: TicketRequest):
    """Short-lived, path-scoped ticket for a URL the browser opens itself. Requires normal authentication."""
    if not password():
        return {"auth_required":False,"ticket":None,"expires":None}
    try:
        ticket,expires=issue_ticket(request.path)
    except ValueError as exc:
        raise HTTPException(400,str(exc)) from None
    return {"auth_required":True,"ticket":ticket,"expires":expires}
