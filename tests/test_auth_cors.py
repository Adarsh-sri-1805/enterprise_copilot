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
    assert client.get(f"/api/settings?access_token={token}").status_code==200
    assert client.post(f"/api/incidents?access_token={token}",json={}).status_code==401  # Query tokens: GET only.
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
