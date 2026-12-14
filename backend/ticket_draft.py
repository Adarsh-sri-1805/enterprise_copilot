"""Ticket-draft node: a structured help-desk ticket draft for investigations that stop for lack of evidence.

The node runs only when the Flow pauses because the evidence is insufficient: the plan asks for essential details
(state ``needs_details``) or the resolution asks for logs (state ``needs_logs``). It never submits a ticket. Creating
a real local ticket stays an explicit operator action (``escalate``).

Facts that could be fabricated are never taken from the model. The model's job is limited to wording: title,
description, symptoms, missing information and next steps. Priority, category, affected system, evidence IDs and
troubleshooting attempts come from stored records. If the model fails or returns an invalid object, a deterministic
draft is built from the same records. If that also fails, the run keeps its existing result and the draft records
a controlled failure.
"""
import logging
import re
from datetime import datetime, timezone

from pydantic import BaseModel, Field

from backend.observability import redact

logger = logging.getLogger(__name__)

PRIORITIES = {"low": "Low", "medium": "Medium", "high": "High", "critical": "Critical"}
FALLBACK_NOTICE = ("Automatic ticket drafting was unavailable, so this draft was built only from the recorded "
                   "incident data. Review and complete it before submitting.")
FAILURE_NOTICE = "A ticket draft could not be prepared. The investigation result above is unchanged."
EVIDENCE_ID = re.compile(r"\bEV-[A-Za-z0-9-]+\b")


class TicketDraftText(BaseModel):
    """The only part of the draft the model writes."""
    title: str = Field(min_length=1, max_length=140)
    description: str = Field(min_length=1, max_length=1500)
    observed_symptoms: list[str] = Field(default_factory=list, max_length=8)
    missing_information: list[str] = Field(default_factory=list, max_length=8)
    recommended_next_steps: list[str] = Field(default_factory=list, max_length=6)


def _clean(text, valid_ids, limit=500):
    text = redact(str(text or "")).strip()
    # Same rule as assistant messages: an evidence ID that is not on record never reaches the operator.
    text = EVIDENCE_ID.sub(lambda match: match[0] if match[0] in valid_ids else "[unverified citation]", text)
    return text[:limit]


def _items(values, valid_ids, limit=8):
    output = []
    for value in values or []:
        cleaned = _clean(value, valid_ids, 300)
        if cleaned and cleaned not in output:
            output.append(cleaned)
    return output[:limit]


def collect_facts(context, run_state, reason_kind):
    """Facts for the draft, taken only from stored records."""
    incident = context.get("incident") or {}
    asset = context.get("asset") or {}
    intake = run_state.get("intake") or {}
    evidence = context.get("evidence") or []
    diagnostics = [item for item in context.get("diagnostics") or [] if item.get("kind") != "verification"]
    proposal = run_state.get("proposal") or {}
    missing = [*(run_state.get("missing_evidence") or []), *(intake.get("missing_information") or [])]
    if not evidence:
        missing.insert(0, "No logs or other evidence are attached to this incident yet.")
    elif context.get("attached_logs") is False:
        # Knowledge-base and history matches are not device telemetry.
        missing.insert(0, "No device logs are attached to this incident yet.")
    attempts = [f"Automated {item.get('check')} check on recorded evidence: {item.get('result')}"
                for item in diagnostics if item.get("check")]
    return {
        "reason": reason_kind,
        "title": intake.get("title") or incident.get("title") or "VPN issue reported",
        "description": incident.get("description") or "",
        "category": intake.get("category") or incident.get("category") or "Unclassified",
        "priority": PRIORITIES.get(str(intake.get("severity") or incident.get("severity") or "").lower(), "Medium"),
        "affected_system": intake.get("service") or asset.get("id") or incident.get("asset_id") or "Unknown",
        "device": asset.get("id") or incident.get("asset_id") or "Unknown",
        "symptoms": [*(intake.get("symptoms") or []), *(intake.get("error_messages") or [])],
        "evidence": [{"id": item["id"], "source": item.get("source", ""), "kind": item.get("kind", "")}
                     for item in evidence if item.get("id")],
        "diagnostics": diagnostics,
        "attempts": attempts,
        "missing": missing,
        "question": run_state.get("question") or "",
        "next_steps": proposal.get("next_steps") or [],
        "summary": run_state.get("summary") or "",
    }


def assemble(facts, text=None):
    """Build the stored draft. ``text`` is validated model wording, or None for the deterministic fallback."""
    valid = {item["id"] for item in facts["evidence"]}
    if text is None:
        description = facts["description"] or "The reporter did not provide a description."
        if facts["summary"]:
            description += "\n\nInvestigation summary so far: " + facts["summary"]
        text = {"title": facts["title"], "description": description, "observed_symptoms": facts["symptoms"],
                "missing_information": facts["missing"],
                "recommended_next_steps": facts["next_steps"] or ([facts["question"]] if facts["question"] else [])}
    # Recorded gaps first, so "no evidence attached" always stays visible.
    missing = _items([*facts["missing"], *text.get("missing_information", [])], valid)
    return {
        "title": _clean(text.get("title") or facts["title"], valid, 140),
        "description": _clean(text.get("description") or facts["description"], valid, 1500),
        "category": _clean(facts["category"], valid, 80),
        "priority": facts["priority"],
        "affected_system": _clean(facts["affected_system"], valid, 120),
        "device": _clean(facts["device"], valid, 80),
        "observed_symptoms": _items(text.get("observed_symptoms") or facts["symptoms"], valid),
        # Evidence and attempts always come from records, so the model cannot add or upgrade them.
        "available_evidence": [f"{item['id']} · {_clean(item['source'], valid, 120)}" for item in facts["evidence"][:12]],
        "missing_information": missing[:8],
        "troubleshooting_attempts": _items(facts["attempts"], valid),
        "recommended_next_steps": _items(text.get("recommended_next_steps") or facts["next_steps"], valid, 6),
        "status": "draft",
        "reason": facts["reason"],
        "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }


INSTRUCTION = ("The investigation stopped because the evidence is insufficient for a reliable answer. Write the "
               "wording for a help-desk ticket draft from the supplied facts only. State the reported symptoms and "
               "what is known, and list what information is still missing. Do not name a root cause, do not say "
               "that any fix or troubleshooting was performed unless it is listed in attempts, and do not invent "
               "devices, versions, users, timestamps or evidence IDs. Next steps must be information-gathering or "
               "triage steps.")


def draft_ticket(run, llm, reason_kind, generate=None):
    """Prepare and store a ticket draft for the paused run. Never raises, except for cancellation."""
    from backend.agent_runtime import Cancelled
    from backend.crew_tasks import RESOLUTION, reason

    try:
        run.stage("support", "Drafting a support ticket")
        context = run.context(include_results=True)
        facts = collect_facts(context, run.state(), reason_kind)
    except Cancelled:
        raise
    except Exception as exc:
        logger.warning("Ticket draft facts unavailable", extra={"event": "ticket_draft.failed",
                                                                "error_type": type(exc).__name__})
        _store(run, {"status": "failed", "source": "none", "reason": reason_kind, "notice": FAILURE_NOTICE},
               "Ticket draft unavailable")
        return None

    source, notice = "generated", ""
    try:
        prompt_facts = {key: facts[key] for key in ("title", "description", "category", "device", "symptoms",
                                                     "evidence", "attempts", "missing", "question", "summary")}
        text = (generate or (lambda: reason(llm, RESOLUTION, INSTRUCTION, TicketDraftText, prompt_facts)))()
        text = TicketDraftText.model_validate(text).model_dump()
    except Cancelled:
        raise
    except Exception as exc:
        # Raw model output and exception text are never stored or shown; only the error type is logged.
        logger.warning("Ticket draft generation failed; using fallback", extra={
            "event": "ticket_draft.fallback", "error_type": type(exc).__name__})
        text, source, notice = None, "fallback", FALLBACK_NOTICE
    try:
        draft = {**assemble(facts, text), "source": source, "notice": notice}
    except Exception as exc:
        logger.warning("Ticket draft could not be assembled", extra={"event": "ticket_draft.failed",
                                                                    "error_type": type(exc).__name__})
        draft = {"status": "failed", "source": "none", "reason": reason_kind, "notice": FAILURE_NOTICE}
    labels = {"generated": "Ticket draft prepared", "fallback": "Ticket draft prepared from records",
              "none": "Ticket draft unavailable"}
    _store(run, draft, labels[draft["source"]])
    return draft


def _store(run, draft, label):
    from backend.agent_runtime import Cancelled
    try:
        run.save_ticket_draft(draft, label)
    except Cancelled:
        raise
    except Exception as exc:
        logger.warning("Ticket draft could not be saved", extra={"event": "ticket_draft.failed",
                                                                "error_type": type(exc).__name__})
