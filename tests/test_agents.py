"""CrewAI orchestration with a stubbed LLM transport.

The real CrewAI Agent/Crew/Task/Flow objects, routing, tools, persistence and guarded actions run unchanged. Only
backend.provider.generate (the HTTP call to Gemini/Groq) is replaced, so no network or API quota is used.
"""
import json
import re
import threading
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from backend.db import Session
from tests.conftest import wait_for

EVIDENCE=re.compile(r"EV-[0-9a-f]{20}")


def answer(schema, ids):
    if schema=="Intake":
        return {"title":"VPN client upgrade blocked","category":"VPN","service":"Remote access VPN","severity":"Medium",
                "symptoms":["Upgrade blocked"],"device_details":["Managed laptop"],"error_messages":["CLIENT_UNSUPPORTED"],
                "missing_information":[],"question":""}
    if schema=="RetrievalSummary":
        return {"summary":"Telemetry shows CLIENT_UNSUPPORTED.","evidence_ids":ids[:3],"gaps":[]}
    if schema=="InvestigationOutput":
        return {"summary":"The VPN client is below the supported baseline.","missing_evidence":[],
                "hypotheses":[{"cause":"Unsupported VPN client","confidence":"High","supporting_evidence":ids[:2],
                               "contradictory_evidence":ids[2:3],"explanation":"Client version check failed.",
                               "checks":["client"]}]}
    if schema=="DiagnosticPlan":
        return {"checks":["client","network"]}
    if schema=="ResolutionOutput":
        return {"recommendation":"Upgrade the VPN client to 5.4.2","reason":"The installed client is unsupported.",
                "prerequisites":["Company Portal access"],"steps":["Open Company Portal","Install VPN client 5.4.2"],
                "supporting_evidence":ids[:2],"expected_outcome":"The tunnel stays connected for five minutes.",
                "requires_confirmation":True,"simulation_actions":["upgrade_client"],"disposition":"recommend",
                "next_steps":[]}
    if schema=="FollowUp":
        return {"answer":f"The client is outdated, see {ids[0]} and EV-ffffffffffffffffffff.",
                "evidence_ids":[ids[0],"EV-ffffffffffffffffffff"]}
    raise AssertionError(f"Unexpected schema {schema}")


class FakeLLM:
    def __init__(self):
        self.calls=[]
        self.fail=None
        self.gate=None

    def __call__(self, provider, model, messages, override=None):
        prompt="\n".join(str(message.get("content","")) for message in messages)
        schema=next(name for name in ("Intake","RetrievalSummary","InvestigationOutput","DiagnosticPlan",
                                      "ResolutionOutput","FollowUp") if f'"title": "{name}"' in prompt)
        self.calls.append(schema)
        if self.gate is not None:
            self.gate.wait(30)
        if self.fail:
            raise ValueError(self.fail)
        ids=list(dict.fromkeys(EVIDENCE.findall(prompt)))
        return "Thought: I can answer from the supplied evidence.\nFinal Answer: "+json.dumps(answer(schema,ids))


@pytest.fixture()
def fake_llm(monkeypatch):
    from backend import provider
    llm=FakeLLM()
    monkeypatch.setattr(provider,"generate",llm)
    monkeypatch.setenv("COPILOT_PROVIDER","gemini")
    monkeypatch.setenv("GEMINI_MODEL","fake-model")
    monkeypatch.setenv("GEMINI_API_KEY","fake-key")
    yield llm
    if llm.gate is not None:
        llm.gate.set()


def run_state(client, conversation_id):
    return client.get(f"/api/conversations/{conversation_id}").json()["run"]


def idle(client, conversation_id):
    return wait_for(lambda:(state:=run_state(client,conversation_id)) and not state["busy"] and state,timeout=180)


def test_full_flow_routing_persistence_and_guarded_verification(client,indexed,fake_llm):
    from backend.agent_db import AgentExecution, RunLease, Stage
    from backend.evidence import EvidenceCitation, EvidenceProvenance
    response=client.post("/api/copilot/launch",json={"demo":1})
    assert response.status_code==201, response.text
    conversation_id=response.json()["id"]
    run=idle(client,conversation_id)
    assert run["state"]=="awaiting_approval", run
    assert fake_llm.calls==["Intake","RetrievalSummary","InvestigationOutput","DiagnosticPlan","InvestigationOutput",
                            "ResolutionOutput"]
    investigation_id=run["id"]
    with Session() as db:
        labels=[row.label for row in db.scalars(select(Stage).where(Stage.investigation_id==investigation_id).order_by(Stage.id))]
        assert labels[:3]==["Queued","Understanding incident","Searching knowledge base and comparing historical incidents"]
        assert "Simulated client check · fail" in labels and "Preparing resolution" in labels
        executions=db.scalars(select(AgentExecution).where(AgentExecution.investigation_id==investigation_id)).all()
        assert [(e.mode,e.status) for e in executions]==[("investigate","succeeded")]
        assert executions[0].started and executions[0].finished and executions[0].duration_ms is not None
        assert db.get(RunLease,investigation_id) is None
        provenance=db.scalars(select(EvidenceProvenance).where(EvidenceProvenance.investigation_id==investigation_id)).all()
        assert provenance and {p.collected_by for p in provenance}=={"Knowledge Retrieval Agent"}
        citations=db.scalars(select(EvidenceCitation).where(EvidenceCitation.investigation_id==investigation_id)).all()
        kinds={(c.finding_type,c.ai_generated) for c in citations}
        assert {("hypothesis",True),("diagnostic",False),("recommendation",True),("retrieval_summary",True)}<=kinds
        assert {c.stance for c in citations if c.finding_type=="hypothesis"}=={"supports","contradicts"}
    trail=client.get(f"/api/investigations/{investigation_id}/evidence").json()
    assert trail["evidence"] and all(item["integrity"]["intact"] for item in trail["evidence"])
    assert any(item["cited_by"] for item in trail["evidence"])

    proposal_id=run["proposal"]["id"]
    approved=client.post(f"/api/conversations/{conversation_id}/commands",json={"action":"approve","proposal_id":proposal_id})
    assert approved.status_code==200 and approved.json()["state"]=="awaiting_verification"
    assert client.post(f"/api/conversations/{conversation_id}/commands",json={"action":"verify"}).status_code==200
    run=idle(client,conversation_id)
    assert run["state"]=="resolved" and run["verification"]["result"]=="pass", run
    with Session() as db:
        modes=[(e.mode,e.status) for e in db.scalars(select(AgentExecution).where(
            AgentExecution.investigation_id==investigation_id).order_by(AgentExecution.id))]
        assert modes==[("investigate","succeeded"),("verify","succeeded")]
        recovery=db.scalars(select(EvidenceProvenance).where(EvidenceProvenance.investigation_id==investigation_id,
                                                             EvidenceProvenance.source_type=="recovery_telemetry")).all()
        assert recovery and all(p.collected_by=="Resolution Agent" for p in recovery)

    asked=client.post(f"/api/conversations/{conversation_id}/commands",json={"action":"question","body":"Why did it fail?"})
    assert asked.status_code==200
    idle(client,conversation_id)
    messages=client.get(f"/api/conversations/{conversation_id}").json()["messages"]
    assert "[unverified citation]" in messages[-1]["body"] and "EV-ffffffffffffffffffff" not in messages[-1]["body"]


def test_provider_failure_is_recorded(client,indexed,fake_llm):
    from backend.agent_db import AgentExecution, RunLease
    fake_llm.fail="Provider rate limit reached. Retry later."
    conversation_id=client.post("/api/copilot/launch",json={"demo":2}).json()["id"]
    run=idle(client,conversation_id)
    assert run["state"]=="error" and run["error"]=="Provider rate limit reached. Retry later."
    with Session() as db:
        execution=db.scalar(select(AgentExecution).where(AgentExecution.investigation_id==run["id"]))
        assert execution.status=="failed" and execution.error_type=="ValueError"
        assert db.get(RunLease,run["id"]) is None
    fake_llm.fail=None
    retried=client.post(f"/api/conversations/{conversation_id}/commands",json={"action":"retry"})
    assert retried.status_code==200
    assert idle(client,conversation_id)["state"]=="awaiting_approval"


def test_cancellation_and_duplicate_prevention(client,indexed,fake_llm):
    from backend.agent_db import AgentExecution
    fake_llm.gate=threading.Event()
    conversation_id=client.post("/api/copilot/launch",json={"demo":3}).json()["id"]
    wait_for(lambda:fake_llm.calls)
    duplicate=client.post(f"/api/conversations/{conversation_id}/commands",json={"action":"investigate","body":"again"})
    assert duplicate.status_code==409
    cancelled=client.post(f"/api/conversations/{conversation_id}/commands",json={"action":"cancel"})
    assert cancelled.json()["cancel_requested"] is True
    fake_llm.gate.set()
    run=idle(client,conversation_id)
    assert run["state"]=="cancelled"
    with Session() as db:
        assert db.scalar(select(AgentExecution.status).where(AgentExecution.investigation_id==run["id"]))=="cancelled"


def busy_run(owner, heartbeat, token="t"*32):
    from backend.agent_db import AgentRun, RunLease
    from backend.db import Conversation, Incident, Investigation
    with Session.begin() as db:
        incident=Incident(title="Lease test",description="x",category="VPN",severity="Low",status="Open")
        db.add(incident)
        db.flush()
        conversation=Conversation(title="Lease test",incident_id=incident.id)
        investigation=Investigation(incident_id=incident.id,state="running")
        db.add_all([conversation,investigation])
        db.flush()
        db.add(AgentRun(id=investigation.id,conversation_id=conversation.id,busy=True,data_state={}))
        db.flush()
        if owner:
            db.add(RunLease(investigation_id=investigation.id,token=token,owner=owner,mode="investigate",heartbeat=heartbeat))
        return investigation.id


def state_of(id):
    from backend.agent_db import AgentRun
    from backend.db import Investigation
    with Session() as db:
        return db.get(Investigation,id).state,db.get(AgentRun,id).busy


def test_restart_interrupts_only_abandoned_work(client):
    from backend import agent_runtime
    old=(datetime.now(timezone.utc)-timedelta(minutes=10)).isoformat(timespec="seconds")
    fresh=datetime.now(timezone.utc).isoformat(timespec="seconds")
    abandoned=busy_run("dead-process",old)
    legacy=busy_run(None,None)
    other_live=busy_run("other-live-process",fresh)
    mine=busy_run(agent_runtime.BOOT_ID,old)
    interrupted=agent_runtime.interrupt_pending()
    assert {abandoned,legacy}<=set(interrupted) and not {other_live,mine}&set(interrupted)
    assert state_of(abandoned)==("interrupted",False) and state_of(legacy)==("interrupted",False)
    assert state_of(other_live)==("running",True) and state_of(mine)==("running",True)
    released=agent_runtime.release_owned()
    assert mine in released and state_of(mine)==("interrupted",False)
    assert state_of(other_live)==("running",True)


def test_superseded_worker_never_writes(client):
    from backend import agent_runtime
    fresh=datetime.now(timezone.utc).isoformat(timespec="seconds")
    id=busy_run(agent_runtime.BOOT_ID,fresh,token="a"*32)
    agent_runtime.worker(id,"investigate","gemini","m",token="b"*32)
    assert state_of(id)==("running",True)
    runtime=agent_runtime.Runtime(id,"gemini","m",token="b"*32)
    with pytest.raises(agent_runtime.Cancelled):
        runtime.check_cancelled()
    agent_runtime.Runtime(id,"gemini","m",token="a"*32).check_cancelled()
