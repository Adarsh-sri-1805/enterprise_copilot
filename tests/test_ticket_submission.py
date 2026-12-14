"""Submitted support tickets carry the latest ticket draft, and keep it through triage, reanalysis and reloads.

Runs the real Flow, escalation tool and ticket worker with the stubbed LLM transport (no network calls).
"""
from sqlalchemy import func, select

from backend.db import LogFile, Session, Ticket
import re

from backend.ticket_draft import OPERATOR_ESCALATION, escalation_reason, ticket_content
from tests.conftest import wait_for
from tests.test_agents import fake_llm, idle  # noqa: F401  (fixture re-export)
from tests.test_clarification import ASK, REPORT, reply

GENERIC = OPERATOR_ESCALATION


def sentences(text):
    return [part for part in re.split(r"(?<=[.!?])\s+", text.strip()) if part]


def assert_concise(issue):
    assert 2 <= len(sentences(issue)) <= 3, issue
    assert GENERIC not in issue and "EV-" not in issue and "###" not in issue and "\n" not in issue


def escalate(client, conversation_id):
    response = client.post(f"/api/conversations/{conversation_id}/commands", json={"action": "escalate"})
    assert response.status_code == 200, response.text
    return idle(client, conversation_id)


def clarified(client, fake_llm):
    fake_llm.patch = {"InvestigationPlan": ASK}
    conversation_id = client.post("/api/copilot/launch", json=REPORT).json()["id"]
    idle(client, conversation_id)
    reply(client, conversation_id, body="Corporate VPN", reply="option")
    idle(client, conversation_id)
    fake_llm.patch = {"InvestigationPlan": ASK, "TicketDraftText": {
        "title": "Corporate VPN authentication failure", "error_messages": ["Authentication failed"]}}
    reply(client, conversation_id, body="It says Authentication failed")
    return conversation_id, idle(client, conversation_id)


def test_latest_draft_becomes_the_ticket_and_survives_triage_and_reload(client, indexed, fake_llm):
    conversation_id, run = clarified(client, fake_llm)
    draft = run["ticket_draft"]
    assert draft["revision"] == 3 and draft["title"] == "Corporate VPN authentication failure"
    run = escalate(client, conversation_id)
    ticket = client.get(f"/api/tickets/{run['ticket_id']}").json()
    assert ticket["title"] == draft["title"] and GENERIC not in ticket["title"]
    issue = ticket["description"]
    assert_concise(issue)
    assert issue.startswith("Corporate VPN issue") and "Reported error: Authentication failed." in issue
    assert issue.endswith("Escalated by the operator for support follow-up.")
    assert "Collect" not in issue and "Automated" not in issue  # no next steps or troubleshooting lists
    # The detailed draft stays with the investigation.
    assert run["ticket_draft"]["revision"] == draft["revision"] and run["ticket_draft"]["missing_information"]
    assert ticket["severity"] == draft["priority"] and ticket["team"] == "Network Operations"
    assert f"Ticket draft revision {draft['revision']}" in ticket["summary"] and "Category: VPN" in ticket["summary"]

    # Triage / reanalysis suggests its own title and summary; neither replaces the submitted issue.
    assert client.post(f"/api/tickets/{ticket['id']}/reanalyze").status_code == 200
    triaged = wait_for(lambda: (item := client.get(f"/api/tickets/{ticket['id']}").json())
                       and item["analysis_state"] in ("complete", "failed") and item)
    assert triaged["analysis_state"] == "complete" and triaged["analysis"]["title"] == "Generic VPN problem"
    assert (triaged["title"], triaged["description"]) == (ticket["title"], issue)
    listed = next(item for item in client.get("/api/tickets").json() if item["id"] == ticket["id"])
    assert listed["title"] == draft["title"] and listed["description"] == issue

    # Escalating again reuses the same ticket.
    assert escalate(client, conversation_id)["ticket_id"] == ticket["id"]
    with Session() as db:
        assert db.scalar(select(func.count()).select_from(Ticket).where(Ticket.incident_id == ticket["incident_id"])) == 1

    # The submitted ticket stays editable through the normal form.
    edited = client.put(f"/api/tickets/{ticket['id']}", json={
        "title": "Edited title", "incident_id": ticket["incident_id"], "severity": ticket["severity"],
        "description": issue + "\n\nOperator note: called the user.", "status": "Escalated", "team": ticket["team"]})
    assert edited.status_code == 200 and edited.json()["title"] == "Edited title"


def test_without_a_valid_draft_the_ticket_is_built_from_records(client, indexed, fake_llm):
    conversation_id = client.post("/api/copilot/launch", json={"demo": 3}).json()["id"]
    run = idle(client, conversation_id)
    assert run["ticket_draft"] is None and run["state"] == "awaiting_approval"
    run = escalate(client, conversation_id)
    ticket = client.get(f"/api/tickets/{run['ticket_id']}").json()
    assert ticket["title"] and GENERIC not in ticket["title"] and ticket["title"] != "Reported from Copilot"
    assert_concise(ticket["description"])
    assert "Built from incident records" in ticket["summary"]


def test_logs_stay_linked_to_the_incident_and_are_not_copied(client, indexed, fake_llm):
    conversation_id, run = clarified(client, fake_llm)
    incident_id = client.get(f"/api/conversations/{conversation_id}").json()["incident_id"]
    csv = ("timestamp,asset_id,level,event,message\n"
           "2026-10-05T09:20:00Z,SYN-QA,ERROR,AUTH_FAILED,QA test authentication failure\n")
    assert client.post("/api/logs", data={"incident_id": str(incident_id)},
                       files={"file": ("qa-escalation.csv", csv.encode(), "text/csv")}).status_code == 201
    with Session() as db:
        before = db.scalar(select(func.count()).select_from(LogFile))
    run = escalate(client, conversation_id)
    ticket = client.get(f"/api/tickets/{run['ticket_id']}").json()
    assert ticket["incident_id"] == incident_id and "qa-escalation.csv" not in ticket["description"]
    with Session() as db:
        assert db.scalar(select(func.count()).select_from(LogFile)) == before
        assert db.scalar(select(LogFile.incident_id).where(LogFile.name == "qa-escalation.csv")) == incident_id


def test_ticket_content_is_concise_grounded_and_redacted():
    draft = {"title": "VPN down", "description": "Long draft text " * 50, "priority": "Critical", "category": "VPN",
             "affected_system": "Corporate VPN", "device": "SYN-001", "started": "9 am",
             "observed_symptoms": ["Tunnel drops after login", "Reconnects fail", "Third symptom"],
             "reported_errors": ["key=AIzaSyFAKEFAKEFAKEFAKEFAKEFAKEFAKEFAKE Authentication failed"],
             "available_evidence": ["EV-" + "a" * 20 + " · LOG-1/1"], "recommended_next_steps": ["Collect logs"],
             "troubleshooting_attempts": ["Automated client check: fail"], "revision": 7}
    content = ticket_content(draft, escalation_reason(GENERIC, {}))
    text = content["description"]
    assert text.startswith("Corporate VPN issue on SYN-001 since 9 am: Tunnel drops after login; Reconnects fail.")
    assert "Third symptom" not in text and "AIza" not in text and "Long draft text" not in text
    assert_concise(text)
    assert content["title"] == "VPN down" and content["severity"] == "Critical" and content["revision"] == 7
    assert ticket_content({**draft, "priority": "Urgent!"}, "r.")["severity"] == "Medium"
    # Unknown values are never presented as facts; a generic title is replaced with confirmed details.
    bare = ticket_content({"title": "Reported from Copilot", "description": "Something cannot connect since morning",
                           "affected_system": "Unknown", "device": "Unknown"}, escalation_reason(GENERIC, {}))
    assert bare["title"] == "Something cannot connect since morning" and "Unknown" not in bare["description"]
    assert bare["description"] == ("Reported issue: Something cannot connect since morning. "
                                   "Escalated by the operator for support follow-up.")


def test_escalation_reason_is_one_short_sentence():
    assert escalation_reason("Gateway outage confirmed. More detail here.", None) == \
        "Escalated because: Gateway outage confirmed."
    assert escalation_reason(GENERIC, {"exhausted": True, "asked": 5}).startswith("Escalated because clarification")
    assert escalation_reason(GENERIC, {}) == "Escalated by the operator for support follow-up."
