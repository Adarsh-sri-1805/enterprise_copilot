"""Interactive clarification and dynamic ticket-draft updates.

Runs the real CrewAI Flow through the API with the stubbed LLM transport from test_agents (no network calls).
"""
from datetime import datetime, timezone

from backend.db import Session
from backend.ticket_draft import ESCALATE_STEP, EXHAUSTED_MESSAGE, MAX_QUESTIONS, UPDATE_FALLBACK_NOTICE
from tests.test_agents import fake_llm, idle  # noqa: F401  (fixture re-export)

REPORT = {"body": "Something cannot connect since morning"}
ASK = {"clarification": "Which device is affected and when did it start?", "checks": []}
SERVICE_Q = "Which service are you unable to connect to?"
ERROR_Q = "Are you receiving any specific error message?"


def start(client, fake_llm):
    fake_llm.patch = {"InvestigationPlan": ASK}
    conversation_id = client.post("/api/copilot/launch", json=REPORT).json()["id"]
    return conversation_id, idle(client, conversation_id)


def reply(client, conversation_id, **payload):
    return client.post(f"/api/conversations/{conversation_id}/commands", json={"action": "answer", **payload})


def device_id():
    from backend.demo import asset_id, seed
    with Session.begin() as db:
        seed(db)
    return asset_id(0)


def test_demonstration_flow_updates_one_draft_and_resumes(client, indexed, fake_llm):
    # The report states when it started; the model extracts it verbatim, but not an unstated service.
    fake_llm.patch = {"InvestigationPlan": ASK,
                      "TicketDraftText": {"started": "since morning", "service": "Corporate VPN"}}
    conversation_id = client.post("/api/copilot/launch", json=REPORT).json()["id"]
    run = idle(client, conversation_id)
    draft = run["ticket_draft"]
    assert run["state"] == "needs_details" and run["question"] == SERVICE_Q
    assert draft["revision"] == 1 and draft["affected_system"] == "Unknown" and draft["started"] == "since morning"
    assert draft["progress"] == {"known": 0, "answered": 0, "total": 3}
    assert run["clarification"]["pending"]["options"][0] == "Corporate VPN"
    assert "Which service is affected" in draft["missing_information"]

    # Selected option: no model call; same draft, next revision.
    calls = len(fake_llm.calls)
    assert reply(client, conversation_id, body="Corporate VPN", reply="option").status_code == 200
    run = idle(client, conversation_id)
    draft = run["ticket_draft"]
    assert len(fake_llm.calls) == calls
    assert draft["revision"] == 2 and draft["affected_system"] == "Corporate VPN" and draft["category"] == "VPN"
    assert "affected_system" in draft["changed"] and "Which service is affected" not in draft["missing_information"]
    assert run["question"] == ERROR_Q and run["clarification"]["asked"] == 2

    # Typed answer: the model extracts the error verbatim and words the device question; it cannot invent a device.
    fake_llm.patch = {"InvestigationPlan": ASK, "TicketDraftText": {
        "error_messages": ["Authentication failed", "Error 691"], "device": "ThinkPad X1",
        "question_field": "device", "question": "Which laptop shows the authentication error?", "options": ["ThinkPad X1"]}}
    reply(client, conversation_id, body="It says Authentication failed")
    run = idle(client, conversation_id)
    draft = run["ticket_draft"]
    assert draft["revision"] == 3 and draft["reported_errors"] == ["Authentication failed"]
    assert draft["device"] == "Unknown" and run["question"] == "Which laptop shows the authentication error?"
    assert run["clarification"]["pending"]["options"] == []
    assert draft["progress"]["known"] == 2

    # Device chosen from the asset list: all details known, the investigation resumes in the same run.
    fake_llm.patch = {}
    reply(client, conversation_id, body="This one", asset_id=device_id())
    run = idle(client, conversation_id)
    assert run["state"] == "awaiting_approval" and run["proposal"]
    draft = run["ticket_draft"]
    assert draft["status"] == "not_required" and draft["revision"] == 5
    assert [entry["revision"] for entry in draft["history"]] == [1, 2, 3, 4, 5]
    messages = [m["body"] for m in client.get(f"/api/conversations/{conversation_id}").json()["messages"]]
    assert "Thanks. I have enough information to continue the investigation." in messages


def test_unknown_and_skip_then_escalation_without_duplicates(client, indexed, fake_llm):
    conversation_id, run = start(client, fake_llm)
    calls = len(fake_llm.calls)
    reply(client, conversation_id, reply="unknown")
    run = idle(client, conversation_id)
    assert run["question"] == ERROR_Q and len(fake_llm.calls) == calls
    assert "Which service is affected (reporter does not know)" in run["ticket_draft"]["missing_information"]
    reply(client, conversation_id, reply="skip")
    run = idle(client, conversation_id)
    assert run["clarification"]["pending"]["field"] == "device"
    reply(client, conversation_id, reply="skip")
    run = idle(client, conversation_id)
    # Nothing confirmed: stop asking, keep everything, recommend manual escalation.
    assert run["state"] == "needs_details" and run["question"] == EXHAUSTED_MESSAGE
    assert run["clarification"]["exhausted"] and run["clarification"]["pending"] is None
    assert run["ticket_draft"]["recommended_next_steps"][0] == ESCALATE_STEP
    assert run["ticket_draft"]["status"] == "draft"
    first = client.post(f"/api/conversations/{conversation_id}/commands", json={"action": "escalate"})
    ticket = idle(client, conversation_id)["ticket_id"]
    client.post(f"/api/conversations/{conversation_id}/commands", json={"action": "escalate"})
    assert first.status_code == 200 and idle(client, conversation_id)["ticket_id"] == ticket


def test_malformed_update_keeps_previous_wording_and_records_answer(client, indexed, fake_llm):
    conversation_id, run = start(client, fake_llm)
    title = run["ticket_draft"]["title"]
    fake_llm.raw = {"TicketDraftText": "{broken <<RAW>>"}
    reply(client, conversation_id, body="Corporate VPN")
    run = idle(client, conversation_id)
    draft = run["ticket_draft"]
    assert run["error"] is None and draft["source"] == "fallback" and draft["notice"] == UPDATE_FALLBACK_NOTICE
    assert draft["title"] == title and draft["affected_system"] == "Corporate VPN" and draft["revision"] == 2
    assert "RAW" not in str(run) and run["question"] == ERROR_Q


def test_invalid_option_and_busy_reply_are_rejected(client, indexed, fake_llm):
    conversation_id, run = start(client, fake_llm)
    bad = reply(client, conversation_id, body="Something not offered", reply="option")
    assert bad.status_code == 422
    assert idle(client, conversation_id)["ticket_draft"]["revision"] == 1


def test_stale_revision_never_overwrites_newer_draft(client, indexed, fake_llm):
    from backend.agent_db import AgentRun, RunLease
    from backend.agent_runtime import BOOT_ID, Runtime
    conversation_id, run = start(client, fake_llm)
    token = "s" * 32
    with Session.begin() as db:
        db.get(AgentRun, run["id"]).busy = True
        db.add(RunLease(investigation_id=run["id"], token=token, owner=BOOT_ID, mode="clarify",
                        heartbeat=datetime.now(timezone.utc).isoformat()))
    runtime = Runtime(run["id"], "gemini", "fake-model", token)
    newer = {**run["ticket_draft"], "title": "Newer"}
    assert runtime.save_ticket_draft({**newer, "title": "Stale"}, "x", base_revision=0) is None
    assert runtime.save_ticket_draft(newer, "x", base_revision=1)["revision"] == 2
    assert runtime.save_ticket_draft({**newer, "title": "Stale"}, "x", base_revision=1) is None
    with Session.begin() as db:
        db.delete(db.get(RunLease, run["id"]))
        db.get(AgentRun, run["id"]).busy = False
    assert idle(client, conversation_id)["ticket_draft"]["title"] == "Newer"


def test_clarification_rounds_are_bounded(client, indexed, fake_llm):
    conversation_id, run = start(client, fake_llm)
    reply(client, conversation_id, body="Corporate VPN", reply="option")
    idle(client, conversation_id)
    reply(client, conversation_id, body="Authentication failed", reply="option")
    idle(client, conversation_id)
    reply(client, conversation_id, body="My work laptop")
    run = idle(client, conversation_id)
    # Every listed detail answered, but the plan still needs something: it asks its own question, within budget.
    rounds = 0
    while run["question"] != EXHAUSTED_MESSAGE:
        assert run["clarification"]["pending"]["field"] == "other" and rounds < MAX_QUESTIONS
        reply(client, conversation_id, body="Since 9 am, at home")
        run = idle(client, conversation_id)
        rounds += 1
    assert run["clarification"]["asked"] == MAX_QUESTIONS and run["clarification"]["exhausted"]
    assert run["ticket_draft"]["device"] == "My work laptop (reported)"


def test_attached_logs_resume_investigation_and_retire_draft(client, indexed, fake_llm):
    conversation_id, run = start(client, fake_llm)
    incident_id = client.get(f"/api/conversations/{conversation_id}").json()["incident_id"]
    csv = ("timestamp,asset_id,level,event,message\n"
           "2026-10-05T09:20:00Z,SYN-QA,ERROR,AUTH_FAILED,QA test authentication failure\n")
    uploaded = client.post("/api/logs", data={"incident_id": str(incident_id)},
                           files={"file": ("qa-test.csv", csv.encode(), "text/csv")})
    assert uploaded.status_code == 201, uploaded.text
    fake_llm.patch = {}
    client.post(f"/api/conversations/{conversation_id}/commands", json={"action": "investigate"})
    run = idle(client, conversation_id)
    assert run["state"] == "awaiting_approval"
    assert run["ticket_draft"]["status"] == "not_required" and run["ticket_draft"]["revision"] == 2
    assert run["clarification"]["pending"] is None


def test_needs_logs_options(client, indexed, fake_llm):
    fake_llm.patch = {"EvaluatedResolution": {"disposition": "request_logs", "next_steps": ["Upload gateway logs"]}}
    conversation_id = client.post("/api/copilot/launch", json={"demo": 7}).json()["id"]
    run = idle(client, conversation_id)
    assert run["state"] == "needs_logs" and run["clarification"]["pending"]["field"] == "logs"
    reply(client, conversation_id, body="I will attach the logs", reply="option")
    run = idle(client, conversation_id)
    assert run["state"] == "needs_logs" and "Attach log file" in run["question"]
    assert run["ticket_draft"]["status"] == "draft"


def test_greeting_and_knowledge_question_are_unchanged(client, indexed, fake_llm):
    conversation_id = client.post("/api/copilot/launch", json={"body": "hello"}).json()["id"]
    run = idle(client, conversation_id) if client.get(f"/api/conversations/{conversation_id}").json()["run"] else None
    messages = client.get(f"/api/conversations/{conversation_id}").json()["messages"]
    assert messages[-1]["body"].startswith("Hello.") and not (run or {}).get("ticket_draft")
    asked = client.post(f"/api/conversations/{conversation_id}/commands",
                        json={"action": "question", "body": "How do I configure the VPN client?"})
    assert asked.status_code == 200
    run = idle(client, conversation_id)
    assert run["ticket_draft"] is None and run["clarification"] is None
    assert "TicketDraftText" not in fake_llm.calls
