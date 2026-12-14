"""Ticket-draft node for insufficient-evidence pauses.

Unit tests drive backend.ticket_draft with an in-memory run and an injected generator. API tests run the real CrewAI
Flow with the stubbed LLM transport from test_agents (no Gemini, Qdrant Cloud or other network calls).
"""
import pytest

from backend.agent_runtime import Cancelled
from backend.provider import ProviderError
from backend.ticket_draft import FALLBACK_NOTICE, FAILURE_NOTICE, draft_ticket
from tests.test_agents import fake_llm, idle  # noqa: F401  (fixture re-export)

EV1, EV2 = "EV-" + "a" * 20, "EV-" + "b" * 20
TEXT = {"title": "VPN drops after login", "description": "The VPN disconnects a few minutes after connecting.",
        "observed_symptoms": ["Tunnel drops after ~5 minutes"], "missing_information": ["Client version"],
        "recommended_next_steps": ["Collect VPN client logs covering a disconnect"]}


class MemoryRun:
    def __init__(self, evidence=(), intake=None, asset=None, diagnostics=(), state=None, broken=False):
        self.stages, self.saved, self.broken = [], [], broken
        self._context = {"incident": {"title": "Reported from Copilot", "description": "VPN keeps disconnecting",
                                      "category": "Unclassified", "severity": "High", "asset_id": None},
                         "asset": asset, "evidence": list(evidence), "diagnostics": list(diagnostics)}
        self._state = {"intake": intake, "question": "Which device is affected?", **(state or {})}

    def stage(self, role, label, detail=""):
        self.stages.append(label)

    def context(self, include_results=False):
        if self.broken:
            raise RuntimeError("database password=hunter2 unavailable")
        return self._context

    def state(self):
        return self._state

    def save_ticket_draft(self, draft, label, **changes):
        self.saved.append((draft, label))
        self.changes = changes
        self.stages.append(label)
        return draft


def evidence(*ids):
    return [{"id": id, "source": f"LOG-1/{n}", "kind": "log"} for n, id in enumerate(ids)]


# 2. Weak / partial evidence: generated draft, evidence and attempts only from records, gaps listed.
def test_partial_evidence_generates_grounded_draft():
    run = MemoryRun(evidence=evidence(EV1), diagnostics=[{"check": "network", "result": "inconclusive"}],
                    state={"missing_evidence": ["Gateway logs"]})
    draft = draft_ticket(run, None, "needs_logs", generate=lambda: {**TEXT, "observed_symptoms": ["Drops"]})
    assert draft["source"] == "generated" and draft["status"] == "draft" and draft["notice"] == ""
    assert draft["available_evidence"] == [f"{EV1} · LOG-1/0"]
    assert draft["troubleshooting_attempts"] == ["Automated network check on recorded evidence: inconclusive"]
    assert draft["missing_information"][:2] == ["Gateway logs", "Client version"]
    assert draft["priority"] == "High" and draft["reason"] == "needs_logs"
    assert run.stages == ["Drafting a support ticket", "Ticket draft prepared"]


# 3. No evidence: minimal draft that says so and asks for information.
def test_no_evidence_draft_states_it_and_asks_for_details():
    run = MemoryRun()
    draft = draft_ticket(run, None, "needs_details", generate=lambda: TEXT)
    assert draft["available_evidence"] == [] and draft["troubleshooting_attempts"] == []
    assert draft["missing_information"][0].startswith("No logs or other evidence")
    assert draft["affected_system"] == "Unknown"


# 4. Valid generation keeps the model's wording but not invented facts.
def test_model_cannot_add_evidence_or_attempts():
    run = MemoryRun(evidence=evidence(EV1))
    text = {**TEXT, "available_evidence": ["EV-cccccccccccccccccccc"], "troubleshooting_attempts": ["Reinstalled"],
            "priority": "Critical"}
    draft = draft_ticket(run, None, "needs_logs", generate=lambda: text)
    assert draft["title"] == TEXT["title"]
    assert draft["available_evidence"] == [f"{EV1} · LOG-1/0"] and draft["troubleshooting_attempts"] == []
    assert draft["priority"] == "High"


# 5. Malformed output (schema violation) -> deterministic fallback, raw output never stored.
def test_malformed_output_falls_back_without_raw_text():
    run = MemoryRun(evidence=evidence(EV1), intake={"title": "VPN drop", "symptoms": ["Disconnects"],
                                                    "error_messages": ["IDLE_TIMEOUT"], "severity": "Low",
                                                    "category": "VPN", "service": "Remote access VPN"})
    draft = draft_ticket(run, None, "needs_details", generate=lambda: {"titel": "<<raw garbage>>"})
    assert draft["source"] == "fallback" and draft["notice"] == FALLBACK_NOTICE
    assert "garbage" not in str(draft)
    assert draft["title"] == "VPN drop" and draft["observed_symptoms"] == ["Disconnects", "IDLE_TIMEOUT"]
    assert draft["priority"] == "Low" and draft["affected_system"] == "Remote access VPN"
    assert draft["recommended_next_steps"] == ["Which device is affected?"]
    assert run.stages[-1] == "Ticket draft prepared from records"


# 6. Provider failure -> fallback; the provider message is not copied into the draft.
def test_provider_failure_falls_back():
    def fail():
        raise ProviderError("rate_limit", "gemini rate limit reached key=AIzaSyFAKEFAKEFAKEFAKEFAKEFAKEFAKEFAKE", True)
    draft = draft_ticket(MemoryRun(), None, "needs_details", generate=fail)
    assert draft["source"] == "fallback" and "rate limit" not in str(draft) and "AIza" not in str(draft)


# 7. Missing optional fields use safe defaults.
def test_missing_optional_fields_have_defaults():
    run = MemoryRun()
    run._context["incident"] = {}
    run._state = {}
    draft = draft_ticket(run, None, "needs_details", generate=lambda: {"title": "VPN", "description": "VPN issue"})
    assert draft["category"] == "Unclassified" and draft["priority"] == "Medium"
    assert draft["affected_system"] == "Unknown" and draft["observed_symptoms"] == []
    assert draft["recommended_next_steps"] == []


# 9. Secrets and unknown evidence IDs are scrubbed (negative test).
def test_secrets_and_unverified_ids_are_scrubbed():
    text = {**TEXT, "description": f"See {EV1} and EV-ffffffffffffffffffff. key AIzaSyFAKEFAKEFAKEFAKEFAKEFAKEFAKEFAKE "
                                   "Authorization: Bearer abcdefghijklmnop password=hunter2"}
    draft = draft_ticket(MemoryRun(evidence=evidence(EV1)), None, "needs_logs", generate=lambda: text)
    body = draft["description"]
    assert EV1 in body and "EV-ffff" not in body and "[unverified citation]" in body
    assert "AIza" not in body and "abcdefghijklmnop" not in body and "hunter2" not in body


# Boundary: a title one character over the limit is rejected and replaced by the record-based fallback;
# list lengths are capped.
def test_boundary_lengths():
    run = MemoryRun(evidence=evidence(*[f"EV-{n:020d}" for n in range(20)]))
    assert draft_ticket(run, None, "needs_logs", generate=lambda: {**TEXT, "title": "x" * 140})["source"] == "generated"
    draft = draft_ticket(run, None, "needs_logs", generate=lambda: {**TEXT, "title": "x" * 141})
    assert draft["source"] == "fallback" and len(draft["available_evidence"]) == 12


# 10. If even the facts cannot be read, the run gets a controlled failure and nothing is raised.
def test_controlled_failure_when_records_unavailable():
    run = MemoryRun(broken=True)
    assert draft_ticket(run, None, "needs_details", generate=lambda: TEXT) is None
    draft, label = run.saved[-1]
    assert draft == {"status": "failed", "source": "none", "reason": "needs_details", "notice": FAILURE_NOTICE}
    assert label == "Ticket draft unavailable" and "hunter2" not in str(run.saved)


def test_cancellation_is_not_swallowed():
    def cancel():
        raise Cancelled
    with pytest.raises(Cancelled):
        draft_ticket(MemoryRun(), None, "needs_details", generate=cancel)


# ---- API / Flow level (real CrewAI Flow, stubbed LLM transport) ----

REPORT = {"body": "My VPN keeps disconnecting at home"}
SERVICE_Q = "Which service are you unable to connect to?"
ASK = {"clarification": "Which device is affected and when did it start?", "checks": []}


# 1 + 8. Sufficient evidence: unchanged path, no draft, no extra model call, citations intact.
def test_normal_investigation_has_no_ticket_draft(client, indexed, fake_llm):
    conversation_id = client.post("/api/copilot/launch", json={"demo": 1}).json()["id"]
    run = idle(client, conversation_id)
    assert run["state"] == "awaiting_approval" and run["ticket_draft"] is None
    assert fake_llm.calls == ["InvestigationPlan", "EvaluatedResolution"]
    assert run["proposal"]["supporting_evidence"]


# 4 (integration). Clarification needed with no logs: the paused run carries a generated draft.
def test_needs_details_returns_generated_draft(client, indexed, fake_llm):
    fake_llm.patch = {"InvestigationPlan": ASK}
    conversation_id = client.post("/api/copilot/launch", json=REPORT).json()["id"]
    run = idle(client, conversation_id)
    # Interactive clarification replaces the plan's generic question with one focused question.
    assert run["state"] == "needs_details" and run["question"] == SERVICE_Q
    assert fake_llm.calls == ["InvestigationPlan", "TicketDraftText"]
    draft = run["ticket_draft"]
    assert draft["status"] == "draft" and draft["source"] == "generated" and draft["reason"] == "needs_details"
    # Retrieval still finds knowledge-base / history records; no device logs are attached.
    assert all(item.startswith("EV-") for item in draft["available_evidence"])
    assert draft["missing_information"][0] == "No device logs are attached to this incident yet."
    messages = client.get(f"/api/conversations/{conversation_id}").json()["messages"]
    assert messages[-1]["body"] == SERVICE_Q
    assert draft["revision"] == 1 and run["clarification"]["pending"]["field"] == "service"


# 5 (integration). Malformed JSON twice (initial + repair) -> fallback draft, run result unchanged.
def test_malformed_model_output_gives_fallback_draft(client, indexed, fake_llm):
    fake_llm.patch = {"InvestigationPlan": ASK}
    fake_llm.raw = {"TicketDraftText": "{not json <<RAW-LLM-OUTPUT>>"}
    conversation_id = client.post("/api/copilot/launch", json=REPORT).json()["id"]
    run = idle(client, conversation_id)
    assert run["state"] == "needs_details" and run["error"] is None
    assert fake_llm.calls == ["InvestigationPlan", "TicketDraftText", "TicketDraftText"]
    assert run["ticket_draft"]["source"] == "fallback" and "RAW-LLM-OUTPUT" not in str(run)


# 8. Request-logs disposition: proposal and its citations are preserved alongside the draft.
def test_request_logs_keeps_proposal_and_adds_draft(client, indexed, fake_llm):
    fake_llm.patch = {"EvaluatedResolution": {"disposition": "request_logs",
                                              "next_steps": ["Upload gateway logs for the failure window"]}}
    conversation_id = client.post("/api/copilot/launch", json={"demo": 2}).json()["id"]
    run = idle(client, conversation_id)
    assert run["state"] == "needs_logs" and run["proposal"]["supporting_evidence"]
    draft = run["ticket_draft"]
    assert draft["source"] == "generated" and draft["available_evidence"]
    assert all(item.split(" · ")[0].startswith("EV-") for item in draft["available_evidence"])
    assert fake_llm.calls == ["InvestigationPlan", "EvaluatedResolution", "TicketDraftText"]


# E (integration). Provider fails only for the draft: the paused run and its question survive.
def test_provider_failure_during_draft_keeps_run(client, indexed, fake_llm):
    fake_llm.patch = {"InvestigationPlan": ASK}
    original = fake_llm.__class__.__call__

    def flaky(self, provider, model, messages, override=None, **kwargs):
        if "TicketDraftText" in str(messages):
            raise ProviderError("timeout", "Provider timed out.", True)
        return original(self, provider, model, messages, override, **kwargs)
    fake_llm.__class__.__call__ = flaky
    try:
        conversation_id = client.post("/api/copilot/launch", json=REPORT).json()["id"]
        run = idle(client, conversation_id)
    finally:
        fake_llm.__class__.__call__ = original
    assert run["state"] == "needs_details" and run["error"] is None
    assert run["question"] == SERVICE_Q and run["ticket_draft"]["source"] == "fallback"
