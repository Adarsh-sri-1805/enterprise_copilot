"""Submitted support tickets carry the latest ticket draft, and keep it through triage, reanalysis and reloads.

Runs the real Flow, escalation tool and ticket worker with the stubbed LLM transport (no network calls).
"""
from sqlalchemy import func, select

from backend.db import LogFile, Session, Ticket
from backend.ticket_draft import OPERATOR_ESCALATION, TICKET_LIMIT, escalation_reason, ticket_content
from tests.conftest import wait_for
from tests.test_agents import fake_llm, idle  # noqa: F401  (fixture re-export)
from tests.test_clarification import ASK, REPORT, reply

GENERIC = OPERATOR_ESCALATION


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
    for heading in ("Incident summary", "Affected system", "Device details", "Observed symptoms",
                    "Reported error messages", "Available evidence and references", "Missing information",
                    "Troubleshooting attempts", "Recommended next steps", "Reason for escalation"):
        assert f"### {heading}\n" in issue
    assert "### Affected system\nCorporate VPN" in issue and "- Authentication failed" in issue
    assert "- The affected device" in issue and len(issue) <= TICKET_LIMIT
    assert issue.rstrip().endswith("The operator escalated the incident to the support team.")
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
    assert ticket["title"] and GENERIC not in ticket["title"]
    assert "### Available evidence and references\n- EV-" in ticket["description"]
    assert "### Troubleshooting attempts\n- Automated" in ticket["description"]
    assert "Built from incident records" in ticket["summary"]


def test_attached_logs_are_referenced_not_copied(client, indexed, fake_llm):
    conversation_id, run = clarified(client, fake_llm)
    incident_id = client.get(f"/api/conversations/{conversation_id}").json()["incident_id"]
    csv = ("timestamp,asset_id,level,event,message\n"
           "2026-10-05T09:20:00Z,SYN-QA,ERROR,AUTH_FAILED,QA test authentication failure\n")
    assert client.post("/api/logs", data={"incident_id": str(incident_id)},
                       files={"file": ("qa-escalation.csv", csv.encode(), "text/csv")}).status_code == 201
    with Session() as db:
        before = db.scalar(select(func.count()).select_from(LogFile))
        log_id = db.scalar(select(LogFile.id).where(LogFile.incident_id == incident_id))
    run = escalate(client, conversation_id)
    ticket = client.get(f"/api/tickets/{run['ticket_id']}").json()
    assert f"- LOG-{log_id} · qa-escalation.csv (attached log file)" in ticket["description"]
    with Session() as db:
        assert db.scalar(select(func.count()).select_from(LogFile)) == before


def test_ticket_content_is_redacted_bounded_and_grounded():
    ev = "EV-" + "a" * 20
    draft = {"title": "VPN down", "description": f"See {ev} and EV-ffffffffffffffffffff key=AIzaSyFAKEFAKEFAKEFAKEFAKEFAKEFAKEFAKE",
             "priority": "Critical", "category": "VPN", "affected_system": "Corporate VPN", "device": "Unknown",
             "available_evidence": [f"{ev} · LOG-1/1"], "observed_symptoms": ["x" * 290] * 40,
             "missing_information": [], "recommended_next_steps": ["Collect logs"], "revision": 7}
    content = ticket_content(draft, "Reason", [(3, "client.log")], ["Collect logs", "Call user"])
    text = content["description"]
    assert len(text) <= TICKET_LIMIT and content["severity"] == "Critical" and content["revision"] == 7
    assert ev in text and "EV-ffff" not in text and "AIza" not in text
    assert "- Collect logs\n- Call user" in text and "…and" in text
    assert "### Missing information\nNone recorded." in text
    # Unknown priority values fall back to a valid ticket severity.
    assert ticket_content({**draft, "priority": "Urgent!"}, "r")["severity"] == "Medium"


def test_escalation_reason_explains_exhausted_clarification():
    assert escalation_reason("Gateway outage confirmed.", None) == "Gateway outage confirmed."
    assert "after 5 question(s)" in escalation_reason(GENERIC, {"exhausted": True, "asked": 5})
    assert escalation_reason(GENERIC, {}) == "The operator escalated the incident to the support team."
