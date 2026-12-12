"""Live investigation updates over SSE: initial snapshot, change-driven updates, reconnection, disconnection."""
import asyncio
import json

import pytest

from backend import agent_api, live
from backend.db import Session


class FakeRequest:
    def __init__(self, connected_ticks):
        self.remaining=connected_ticks

    async def is_disconnected(self):
        self.remaining-=1
        return self.remaining<0


def conversation_with_run(client):
    response=client.post("/api/copilot/launch",json={"body":"SSE test: VPN drops every hour"})
    assert response.status_code==201
    return response.json()["id"]


async def collect(stream, on_chunk=None):
    chunks=[]
    async for chunk in stream:
        chunks.append(chunk)
        if on_chunk:
            on_chunk(chunk,chunks)
    return chunks


def data_events(chunks):
    return [json.loads(chunk[6:]) for chunk in chunks if chunk.startswith("data: ")]


@pytest.fixture(autouse=True)
def fast_ticks(monkeypatch):
    monkeypatch.setattr(agent_api,"SSE_TICK_SECONDS",0.01)
    monkeypatch.setattr(agent_api,"SSE_KEEPALIVE_SECONDS",0.05)


def test_stream_starts_with_snapshot_and_pushes_stage_updates(client):
    from backend.agent_db import Stage
    conversation_id=conversation_with_run(client)
    run_id=client.get(f"/api/conversations/{conversation_id}").json()["run"]["id"]

    def add_stage(chunk, chunks):
        if len(data_events(chunks))==1 and chunk.startswith("data: "):
            with Session.begin() as db:
                db.add(Stage(investigation_id=run_id,agent="Workbench",label="Live update test",detail=""))
    before=live.version()
    chunks=asyncio.run(collect(agent_api.event_stream(conversation_id,FakeRequest(40)),add_stage))
    assert live.version()>before
    assert chunks[0]=="retry: 3000\n\n"
    events=data_events(chunks)
    assert len(events)==2
    assert events[0]["run"]["id"]==run_id
    assert events[1]["stages"][-1]["label"]=="Live update test"
    assert any(chunk.startswith(": keepalive") for chunk in chunks)


def test_reconnection_gets_full_state_again(client):
    conversation_id=conversation_with_run(client)
    first=data_events(asyncio.run(collect(agent_api.event_stream(conversation_id,FakeRequest(2)))))
    second=data_events(asyncio.run(collect(agent_api.event_stream(conversation_id,FakeRequest(2)))))
    assert first and second and first[0]==second[0]


def test_client_disconnect_ends_stream_immediately(client):
    conversation_id=conversation_with_run(client)
    chunks=asyncio.run(collect(agent_api.event_stream(conversation_id,FakeRequest(0))))
    assert chunks==["retry: 3000\n\n"]


def test_stream_lifetime_is_capped(client):
    conversation_id=conversation_with_run(client)
    chunks=asyncio.run(asyncio.wait_for(collect(agent_api.event_stream(conversation_id,FakeRequest(10**9),
                                                                         max_seconds=0.2)),5))
    assert data_events(chunks)


def test_events_endpoint_over_http(client,monkeypatch):
    monkeypatch.setattr(agent_api,"SSE_MAX_SECONDS",0.3)
    conversation_id=conversation_with_run(client)
    response=client.get(f"/api/conversations/{conversation_id}/events")
    assert response.status_code==200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.headers["cache-control"]=="no-cache"
    assert "data: " in response.text
    assert client.get("/api/conversations/999999/events").status_code==404
