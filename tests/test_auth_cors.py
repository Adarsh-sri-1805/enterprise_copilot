"""Access control (APP_PASSWORD) and CORS for a separately hosted frontend."""
import base64
import time

import pytest

from backend import auth

ORIGIN="https://frontend.example"


@pytest.fixture()
def protected(monkeypatch):
    monkeypatch.setenv("APP_PASSWORD","correct horse")
    monkeypatch.setenv("APP_USERNAME","")
    monkeypatch.setenv("APP_SECRET_KEY","")


def test_open_when_no_password(client):
    assert client.get("/api/settings").status_code==200
    assert client.get("/api/auth/status").json()=={"auth_required":False}


def test_requests_are_rejected_without_credentials(client,protected):
    page=client.get("/api/settings")
    assert page.status_code==401 and page.headers["www-authenticate"].startswith("Basic")
    cross_origin=client.get("/api/settings",headers={"Origin":ORIGIN})
    assert cross_origin.status_code==401 and "www-authenticate" not in cross_origin.headers
    assert cross_origin.headers["access-control-allow-origin"]==ORIGIN
    assert client.get("/api/health").status_code==200
    assert client.get("/api/auth/status").json()=={"auth_required":True}


def test_token_flow(client,protected):
    assert client.post("/api/auth/token",json={"password":"wrong"}).status_code==401
    response=client.post("/api/auth/token",json={"password":"correct horse"},headers={"Origin":ORIGIN})
    assert response.status_code==200
    token=response.json()["token"]
    assert client.get("/api/settings",headers={"Authorization":f"Bearer {token}","Origin":ORIGIN}).status_code==200
    # The long-lived token is never accepted in a URL (it would leak through history, proxies and referrers).
    assert client.get(f"/api/settings?access_token={token}").status_code==401
    assert client.get(f"/api/settings?ticket={token}").status_code==401
    assert client.get("/api/settings",headers={"Authorization":"Bearer v1.1.forged"}).status_code==401


def test_basic_auth_for_same_origin_hosting(client,protected):
    good=base64.b64encode(b"admin:correct horse").decode()
    bad=base64.b64encode(b"admin:nope").decode()
    assert client.get("/api/settings",headers={"Authorization":f"Basic {good}"}).status_code==200
    assert client.get("/api/settings",headers={"Authorization":f"Basic {bad}"}).status_code==401


def test_tokens_expire_and_rotate_with_password(protected,monkeypatch):
    token,expires=auth.issue_token(now=time.time()-auth.token_ttl()-10)
    assert not auth.valid_token(token)
    token,_=auth.issue_token()
    assert auth.valid_token(token)
    monkeypatch.setenv("APP_PASSWORD","rotated")
    assert not auth.valid_token(token)


def test_cors_preflight(client,protected):
    allowed=client.options("/api/conversations/1/commands",headers={
        "Origin":ORIGIN,"Access-Control-Request-Method":"POST","Access-Control-Request-Headers":"authorization,content-type"})
    assert allowed.status_code==200 and allowed.headers["access-control-allow-origin"]==ORIGIN
    assert "authorization" in allowed.headers["access-control-allow-headers"].lower()
    denied=client.options("/api/settings",headers={"Origin":"https://evil.example","Access-Control-Request-Method":"GET"})
    assert "access-control-allow-origin" not in denied.headers


def bearer(client):
    token=client.post("/api/auth/token",json={"password":"correct horse"}).json()["token"]
    return {"Authorization":f"Bearer {token}"}


def test_ticket_opens_only_its_own_path(client,protected):
    from backend.db import Incident, Session
    with Session.begin() as db:
        incident=Incident(title="Ticket test",description="x",category="VPN",severity="Low",status="Open")
        db.add(incident)
        db.flush()
        incident_id=incident.id
    path=f"/api/incidents/{incident_id}/report"
    assert client.post("/api/auth/ticket",json={"path":path}).status_code==401  # needs normal authentication
    issued=client.post("/api/auth/ticket",json={"path":path},headers=bearer(client)).json()
    ticket=issued["ticket"]
    assert ticket.startswith("t1.") and issued["expires"]-time.time()<=auth.TICKET_TTL+1
    assert client.get(f"{path}?ticket={ticket}").status_code==200
    assert client.get(path).status_code==401
    assert client.get(f"/api/incidents/{incident_id+1}/report?ticket={ticket}").status_code==401  # other id
    assert client.get(f"/api/settings?ticket={ticket}").status_code==401                         # other path
    assert client.delete(f"/api/incidents/{incident_id}?ticket={ticket}").status_code==401         # GET only
    assert client.get(f"{path}?ticket={ticket[:-2]}xx").status_code==401                           # tampered


def test_tickets_expire_and_are_limited_to_stream_and_download_paths(client,protected):
    path="/api/conversations/7/events"
    stale,_=auth.issue_ticket(path,now=time.time()-auth.TICKET_TTL-5)
    assert not auth.valid_ticket(stale,path)
    fresh,_=auth.issue_ticket(path)
    assert auth.valid_ticket(fresh,path) and not auth.valid_ticket(fresh,"/api/conversations/8/events")
    for allowed in ("/api/evidence/artifacts/3/download","/api/documents/4"):
        assert client.post("/api/auth/ticket",json={"path":allowed},headers=bearer(client)).status_code==200
    refused=client.post("/api/auth/ticket",json={"path":"/api/settings"},headers=bearer(client))
    assert refused.status_code==400
    with pytest.raises(ValueError):
        auth.issue_ticket("/api/conversations/7/commands")


def test_ticket_endpoint_without_password(client):
    assert client.post("/api/auth/ticket",json={"path":"/api/conversations/1/events"}).json()["ticket"] is None


def test_operator_commands_accept_configured_frontend_and_reject_other_sites(client,monkeypatch):
    monkeypatch.setenv("CORS_ORIGINS","https://copilot.example.vercel.app")
    monkeypatch.setenv("CORS_ORIGIN_REGEX",r"^https://copilot-[a-z0-9-]+\.vercel\.app$")
    def launch(origin):
        return client.post("/api/copilot/launch",json={"message":"VPN keeps dropping"},headers={"Origin":origin}).status_code
    assert launch("https://evil.example")==403
    # DNS rebinding: Origin and Host both name the attacker's domain; the Host header must not grant trust.
    assert client.post("/api/copilot/launch",json={"message":"VPN keeps dropping"},
                       headers={"Origin":"http://rebind.example","Host":"rebind.example"}).status_code==403
    for origin in ("https://copilot.example.vercel.app","https://copilot-git-main-x.vercel.app",
                   "http://localhost:5173"):
        assert launch(origin)!=403, origin
