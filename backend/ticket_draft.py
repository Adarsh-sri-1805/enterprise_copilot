"""Ticket-draft node and interactive clarification for investigations that lack evidence.

The node runs when the Flow pauses because the evidence is insufficient: the plan needs essential details
(``needs_details``) or the resolution needs logs (``needs_logs``). It keeps one help-desk ticket draft per
conversation and updates it as the operator answers questions, selects a device or attaches logs. It never submits a
ticket; creating a real local ticket stays an explicit operator action (``escalate``).

Grounding rules:
- Priority, evidence IDs and troubleshooting attempts come from stored records only.
- Confirmed details (service, error message, device, start time) come from the operator: a value the model extracts
  is kept only if it appears verbatim in what the operator wrote; otherwise the answer to the pending question is
  recorded as typed. Selected options and devices chosen from the asset list are recorded as given.
- The model writes wording (title, description, symptoms, next steps) and proposes the next question. If it fails or
  returns an invalid object, the previous valid wording is kept, or a deterministic draft is built from records.

Clarification asks one question at a time, never asks again for a detail that is already answered, accepts "I don't
know" and "skip", and stops after ``MAX_QUESTIONS``. Then it recommends manual escalation and keeps everything
collected so far.
"""
import logging
import re
from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, Field

from backend.observability import redact

logger = logging.getLogger(__name__)

PRIORITIES = {"low": "Low", "medium": "Medium", "high": "High", "critical": "Critical"}
FALLBACK_NOTICE = ("Automatic ticket drafting was unavailable, so this draft was built only from the recorded "
                   "incident data. Review and complete it before submitting.")
UPDATE_FALLBACK_NOTICE = ("Automatic wording update was unavailable. Your answer was still recorded exactly as you "
                          "gave it.")
FAILURE_NOTICE = "A ticket draft could not be prepared. The investigation result above is unchanged."
NOT_REQUIRED_NOTICE = ("The investigation now has enough information, so this draft is no longer required. It is "
                       "kept for reference.")
EXHAUSTED_MESSAGE = ("I could not collect enough information for a reliable investigation. Everything gathered so "
                     "far is saved in the ticket draft. Use **Create support ticket** to hand it to the support team, "
                     "or attach logs and choose **Reconsider attached logs**.")
RESUME_MESSAGE = "Thanks. I have enough information to continue the investigation."
WAIT_MESSAGE = "Attach the logs with **Attach log file**. The investigation continues after the upload."
ESCALATE_STEP = "Escalate to the support team using this draft."
EVIDENCE_ID = re.compile(r"\bEV-[A-Za-z0-9-]+\b")

MAX_QUESTIONS = 5
REQUIRED = ("service", "error_message", "device")
SLOTS = {
    "service": {"question": "Which service are you unable to connect to?",
                "options": ["Corporate VPN", "Email", "Wi-Fi or office network", "Internal web application"],
                "missing": "Which service is affected"},
    "error_message": {"question": "Are you receiving any specific error message?",
                      "options": ["Authentication failed", "Connection timed out", "No error message is shown"],
                      "missing": "The exact error message"},
    "device": {"question": "Which device is affected? Select it in the device list below, or describe it.",
               "options": [], "missing": "The affected device"},
}
LOGS_QUESTION = {"field": "logs", "question": "Can you attach VPN client or device logs that cover the failure?",
                 "options": ["I will attach the logs", "Logs are not available"]}
REPLY_TEXT = {"unknown": "I don't know.", "skip": "Skip this question."}
TRACKED = ("title", "description", "category", "priority", "affected_system", "device", "started", "reported_errors",
           "observed_symptoms", "available_evidence", "missing_information", "troubleshooting_attempts",
           "recommended_next_steps", "status")


class TicketDraftText(BaseModel):
    """The only part of the draft the model writes, plus details it may extract from the operator's words."""
    title: str = Field(min_length=1, max_length=140)
    description: str = Field(min_length=1, max_length=1500)
    observed_symptoms: list[str] = Field(default_factory=list, max_length=8)
    missing_information: list[str] = Field(default_factory=list, max_length=8)
    recommended_next_steps: list[str] = Field(default_factory=list, max_length=6)
    service: str = Field("", max_length=100)
    error_messages: list[str] = Field(default_factory=list, max_length=4)
    device: str = Field("", max_length=100)
    started: str = Field("", max_length=80)
    question: str = Field("", max_length=300)
    question_field: Literal["service", "error_message", "device", ""] = ""
    options: list[str] = Field(default_factory=list, max_length=4)


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _norm(text):
    return " ".join(str(text or "").lower().split())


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


# ---- clarification state -------------------------------------------------------------------------------------------

def new_clarification():
    return {"slots": {}, "asked": 0, "max": MAX_QUESTIONS, "pending": None, "history": [], "exhausted": False}


def copy_clarification(stored):
    clar = {**new_clarification(), **(stored or {})}
    clar.update(slots=dict(clar["slots"]), history=list(clar["history"]), pending=None)
    clar.pop("reply", None)
    return clar


def known(clar, field):
    return ((clar or {}).get("slots", {}).get(field) or {}).get("status") == "known"


def next_field(clar, preferred=""):
    open_fields = [field for field in REQUIRED if field not in clar["slots"]]
    return preferred if preferred in open_fields else (open_fields[0] if open_fields else None)


def extract(text, source):
    """Details the model extracted, kept only when they are the operator's own words."""
    if not text or not source:
        return {}
    source = _norm(source)
    found = {key: text[key].strip() for key in ("service", "device", "started")
             if text.get(key, "").strip() and _norm(text[key]) in source}
    errors = [item.strip() for item in text.get("error_messages") or [] if item.strip() and _norm(item) in source]
    if errors:
        found["error_message"] = "; ".join(dict.fromkeys(errors))
    return found


def fill(clar, found, origin):
    for field, value in found.items():
        if not known(clar, field):
            clar["slots"][field] = {"status": "known", "value": _clean(value, set(), 200), "origin": origin}


def fill_device(clar, context):
    asset = (context.get("asset") or {}).get("id") or (context.get("incident") or {}).get("asset_id")
    if asset:
        clar["slots"]["device"] = {"status": "known", "value": str(asset), "origin": "device"}


def ask(clar, field, text=None):
    """One focused question. The model's wording is used only when it targets the same missing detail."""
    base = SLOTS[field]
    question, options = base["question"], list(base["options"])
    if text and text.get("question_field") == field and text.get("question", "").strip():
        question = _clean(text["question"], set(), 300)
        # Device names are never suggested by the model: devices come from the asset list.
        if field != "device" and text.get("options"):
            options = [item for item in dict.fromkeys(_clean(value, set(), 60) for value in text["options"]) if item][:4]
    clar["asked"] += 1
    clar["pending"] = {"field": field, "question": question, "options": options, "round": clar["asked"]}
    return question


def ask_other(clar, question):
    clar["asked"] += 1
    clar["pending"] = {"field": "other", "question": _clean(question, set(), 600), "options": [],
                       "round": clar["asked"]}
    return clar["pending"]["question"]


def exhaust(clar):
    clar["exhausted"], clar["pending"] = True, None
    return EXHAUSTED_MESSAGE


def public_clarification(clar):
    if not clar:
        return None
    return {key: clar.get(key) for key in ("pending", "asked", "max", "exhausted")} | {
        "history": (clar.get("history") or [])[-6:],
        "slots": {key: {"status": slot["status"], "value": slot.get("value", "")}
                  for key, slot in (clar.get("slots") or {}).items()}}


# ---- draft assembly ------------------------------------------------------------------------------------------------

def collect_facts(context, run_state, reason_kind, clar=None):
    """Facts for the draft, taken only from stored records."""
    incident = context.get("incident") or {}
    asset = context.get("asset") or {}
    intake = run_state.get("intake") or {}
    evidence = context.get("evidence") or []
    diagnostics = [item for item in context.get("diagnostics") or [] if item.get("kind") != "verification"]
    proposal = run_state.get("proposal") or {}
    clarifying = clar is not None and reason_kind == "needs_details"
    # While clarifying, gaps are tracked per question so that answered gaps disappear from the draft.
    missing = [] if clarifying else [*(run_state.get("missing_evidence") or []),
                                     *(intake.get("missing_information") or [])]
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
        "affected_system": "Unknown" if clarifying else (
            intake.get("service") or asset.get("id") or incident.get("asset_id") or "Unknown"),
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


def _category(service, fallback):
    if fallback not in ("Unclassified", "Conversation", "IT Support") or not service:
        return fallback
    lowered = service.lower()
    for words, category in ((("vpn", "anyconnect", "ipsec"), "VPN"), (("mail", "outlook"), "Email"),
                            (("wi-fi", "wifi", "wireless", "network"), "Network"), (("application",), "Application")):
        if any(word in lowered for word in words):
            return category
    return fallback


def assemble(facts, text=None, previous=None, clar=None):
    """Build the stored draft. ``text`` is validated model wording; None keeps the previous wording or falls back to
    a deterministic draft from records."""
    valid = {item["id"] for item in facts["evidence"]}
    previous = previous if previous and previous.get("status") == "draft" else None
    if text is None and previous:
        text = {key: previous.get(key) for key in ("title", "description", "observed_symptoms",
                                                    "recommended_next_steps")}
    if text is None:
        description = facts["description"] or "The reporter did not provide a description."
        if facts["summary"]:
            description += "\n\nInvestigation summary so far: " + facts["summary"]
        text = {"title": facts["title"], "description": description, "observed_symptoms": facts["symptoms"],
                "recommended_next_steps": facts["next_steps"] or ([facts["question"]] if facts["question"] else [])}
    slots = (clar or {}).get("slots", {})

    def value(field):
        return slots[field]["value"] if known(clar, field) else ""

    # Recorded gaps first, so "no evidence attached" always stays visible.
    missing = list(facts["missing"])
    if clar is not None and facts["reason"] == "needs_details":
        for field in REQUIRED:
            slot = slots.get(field)
            if slot is None:
                missing.append(SLOTS[field]["missing"])
            elif slot["status"] != "known":
                missing.append(SLOTS[field]["missing"] + (" (reporter does not know)" if slot["status"] == "unknown"
                                                          else " (question skipped)"))
    else:
        missing += text.get("missing_information") or []
    device = facts["device"]
    if device == "Unknown" and value("device"):
        device = value("device") + " (reported)"
    steps = _items(text.get("recommended_next_steps") or facts["next_steps"], valid, 6)
    if clar and clar.get("exhausted") and ESCALATE_STEP not in steps:
        steps = [ESCALATE_STEP, *steps][:6]
    draft = {
        "title": _clean(text.get("title") or facts["title"], valid, 140),
        "description": _clean(text.get("description") or facts["description"], valid, 1500),
        "category": _clean(_category(value("service"), facts["category"]), valid, 80),
        "priority": facts["priority"],
        "affected_system": _clean(value("service") or facts["affected_system"], valid, 120),
        "device": _clean(device, valid, 80),
        "started": _clean(value("started"), valid, 80),
        "reported_errors": _items([value("error_message")] if value("error_message") else [], valid, 4),
        "observed_symptoms": _items(text.get("observed_symptoms") or facts["symptoms"], valid),
        # Evidence and attempts always come from records, so the model cannot add or upgrade them.
        "available_evidence": [f"{item['id']} · {_clean(item['source'], valid, 120)}" for item in facts["evidence"][:12]],
        "missing_information": _items(missing, valid),
        "troubleshooting_attempts": _items(facts["attempts"], valid),
        "recommended_next_steps": steps,
        "status": "draft",
        "reason": facts["reason"],
        "created": (previous or {}).get("created") or _now(),
    }
    if clar is not None and facts["reason"] == "needs_details":
        draft["progress"] = {"known": sum(known(clar, field) for field in REQUIRED),
                             "answered": sum(field in slots for field in REQUIRED), "total": len(REQUIRED)}
    return draft


def stamp(draft, current):
    """Revision bookkeeping, applied inside the saving transaction against the stored draft."""
    current = current if isinstance(current, dict) and current.get("status") != "failed" else None
    revision = (current or {}).get("revision", 0) + 1
    changed = [key for key in TRACKED if current and draft.get(key) != current.get(key)]
    updated = _now()
    history = [*(current or {}).get("history", []),
               {"revision": revision, "updated": updated, "changed": changed, "source": draft.get("source", ""),
                "status": draft.get("status")}][-10:]
    return {**draft, "revision": revision, "updated": updated, "changed": changed, "history": history,
            "created": (current or {}).get("created") or draft.get("created") or updated}


def retire(draft):
    """Mark a draft no longer required without deleting it or its history."""
    return {**draft, "status": "not_required", "notice": NOT_REQUIRED_NOTICE}


# ---- model turn ----------------------------------------------------------------------------------------------------

INSTRUCTION = ("The investigation stopped because the evidence is insufficient for a reliable answer. Write the "
               "wording for a help-desk ticket draft from the supplied facts only. State the reported symptoms and "
               "what is known. Do not name a root cause, do not say that any fix or troubleshooting was performed "
               "unless it is listed in attempts, and do not invent devices, versions, users, timestamps or evidence "
               "IDs. Next steps must be information-gathering or triage steps. Fill service, error_messages, device "
               "and started only when latest_operator_answer states them, copying the operator's exact words; "
               "otherwise leave them empty. Then write one short follow-up question about the most important detail "
               "listed in open_details, set question_field to that detail, and offer up to four short answer options "
               "only when the answer is usually one of a few common values. Never ask about confirmed_details.")


def model_turn(llm, facts, clar, source, generate=None):
    from backend.agent_runtime import Cancelled
    from backend.crew_tasks import RESOLUTION, reason

    prompt = {key: facts[key] for key in ("title", "description", "category", "device", "symptoms", "evidence",
                                          "attempts", "missing", "question", "summary")}
    if clar is not None:
        prompt.update(confirmed_details={key: slot.get("value") or slot["status"]
                                         for key, slot in clar["slots"].items()},
                      open_details=[field for field in REQUIRED if field not in clar["slots"]],
                      questions_and_answers=clar["history"][-6:], latest_operator_answer=source)
    try:
        text = (generate or (lambda: reason(llm, RESOLUTION, INSTRUCTION, TicketDraftText, prompt)))()
        return TicketDraftText.model_validate(text).model_dump()
    except Cancelled:
        raise
    except Exception as exc:
        # Raw model output and exception text are never stored or shown; only the error type is logged.
        logger.warning("Ticket draft generation failed; using fallback", extra={
            "event": "ticket_draft.fallback", "error_type": type(exc).__name__})
        return None


def _finish(draft, text, previous):
    previous = previous if previous and previous.get("status") == "draft" else None
    if text is not None:
        return {**draft, "source": "generated", "notice": ""}, ("Ticket draft updated" if previous
                                                                 else "Ticket draft prepared")
    if previous:
        return {**draft, "source": "fallback", "notice": UPDATE_FALLBACK_NOTICE}, "Ticket draft updated from records"
    return {**draft, "source": "fallback", "notice": FALLBACK_NOTICE}, "Ticket draft prepared from records"


def _store(run, draft, label, **changes):
    from backend.agent_runtime import Cancelled
    try:
        return run.save_ticket_draft(draft, label, **changes)
    except Cancelled:
        raise
    except Exception as exc:
        logger.warning("Ticket draft could not be saved", extra={"event": "ticket_draft.failed",
                                                                "error_type": type(exc).__name__})
        return None


def _failed(reason_kind):
    return {"status": "failed", "source": "none", "reason": reason_kind, "notice": FAILURE_NOTICE}


def _revision(draft):
    return (draft or {}).get("revision")


# ---- entry points called by the Flow -------------------------------------------------------------------------------

def draft_ticket(run, llm, reason_kind, generate=None):
    """Prepare or update the draft for a paused run (needs_logs). Never raises, except for cancellation."""
    from backend.agent_runtime import Cancelled

    try:
        run.stage("support", "Drafting a support ticket")
        context = run.context(include_results=True)
        state = run.state()
        facts = collect_facts(context, state, reason_kind)
    except Cancelled:
        raise
    except Exception as exc:
        logger.warning("Ticket draft facts unavailable", extra={"event": "ticket_draft.failed",
                                                                "error_type": type(exc).__name__})
        _store(run, _failed(reason_kind), "Ticket draft unavailable")
        return None

    previous = state.get("ticket_draft")
    changes, clar = {}, None
    if reason_kind == "needs_logs":
        clar = copy_clarification(state.get("clarification"))
        if clar["asked"] >= MAX_QUESTIONS:
            changes["message"] = exhaust(clar)
        else:
            clar["asked"] += 1
            clar["pending"] = {**LOGS_QUESTION, "round": clar["asked"]}
        changes["clarification"] = clar
    text = model_turn(llm, facts, None, "", generate)
    try:
        draft, label = _finish(assemble(facts, text, previous, clar), text, previous)
    except Exception as exc:
        logger.warning("Ticket draft could not be assembled", extra={"event": "ticket_draft.failed",
                                                                    "error_type": type(exc).__name__})
        if previous and previous.get("status") == "draft":
            _store(run, None, "Ticket draft update failed", **changes)
            return previous
        draft, label = _failed(reason_kind), "Ticket draft unavailable"
    _store(run, draft, label, base_revision=_revision(previous), **changes)
    return draft


def begin_clarification(run, llm, plan_question, generate=None):
    """Called when the plan needs essential details. Starts (or continues) focused clarification, updates the draft
    and pauses the run with one question. Falls back to the plan's own question if anything fails."""
    from backend.agent_runtime import Cancelled

    try:
        run.stage("support", "Drafting a support ticket")
        context = run.context(include_results=True)
        state = run.state()
        clar = copy_clarification(state.get("clarification"))
        first = not clar["history"] and not clar["slots"]
        facts = collect_facts(context, state, "needs_details", clar)
        report = "\n".join([facts["description"], *(m["body"] for m in context.get("conversation", [])
                                                     if m.get("role") == "operator")]) if first else ""
        text = model_turn(llm, facts, clar, report, generate)
        if first:
            fill(clar, extract(text, report), "report")
        fill_device(clar, context)
        field = next_field(clar, (text or {}).get("question_field", ""))
        if clar["exhausted"] or clar["asked"] >= MAX_QUESTIONS:
            question = exhaust(clar)
        elif field:
            question = ask(clar, field, text)
        else:
            # Every listed detail is answered; ask the investigation's own, more specific question.
            question = ask_other(clar, plan_question)
        previous = state.get("ticket_draft")
        draft, label = _finish(assemble(facts, text, previous, clar), text, previous)
    except Cancelled:
        raise
    except Exception as exc:
        logger.warning("Clarification could not start", extra={"event": "ticket_draft.failed",
                                                               "error_type": type(exc).__name__})
        run.pause("needs_details", plan_question)
        _store(run, _failed("needs_details"), "Ticket draft unavailable")
        return None
    if _store(run, draft, label, base_revision=_revision(previous), clarification=clar,
              pause=("needs_details", question)) is None:
        run.pause("needs_details", question)
    return draft


def continue_clarification(run, llm, generate=None):
    """Apply the operator's reply to the pending question.
    Returns "ask", "wait", "escalate", "resume" or "stale"."""
    from backend.agent_runtime import Cancelled

    state = run.state()
    stored = state.get("clarification") or {}
    reply, pending = stored.get("reply"), stored.get("pending")
    if not reply or not pending:
        return "resume"
    run.stage("support", "Updating the ticket draft")
    clar = copy_clarification(stored)
    field, kind, answer = pending["field"], reply["kind"], reply["body"]
    reason_kind = "needs_logs" if field == "logs" else "needs_details"
    previous = state.get("ticket_draft")
    try:
        context = run.context(include_results=True)
        facts = collect_facts(context, state, reason_kind, clar)
        text = model_turn(llm, facts, clar, answer, generate) if kind == "text" else None
        if field in SLOTS:
            if kind in REPLY_TEXT:
                clar["slots"][field] = {"status": "unknown" if kind == "unknown" else "skipped", "value": "",
                                        "origin": "answer"}
            elif kind == "option":
                clar["slots"][field] = {"status": "known", "value": _clean(answer, set(), 200), "origin": "option"}
            else:
                fill(clar, extract(text, answer), "answer")
                if field not in clar["slots"]:
                    # The operator answered this exact question; record the answer as typed.
                    clar["slots"][field] = {"status": "known", "value": _clean(answer, set(), 200), "origin": "answer"}
        elif kind == "text":
            fill(clar, extract(text, answer), "answer")
        fill_device(clar, context)
        clar["history"] = [*clar["history"], {"field": field, "question": pending["question"],
                                              "answer": _clean(answer, set(), 300), "kind": kind}][-12:]
        message = pause = None
        if field == "logs":
            outcome = ("escalate" if kind in REPLY_TEXT or answer == LOGS_QUESTION["options"][1]
                       else "wait" if answer == LOGS_QUESTION["options"][0] else "resume")
        elif field == "other":
            outcome = "resume" if kind == "text" else "escalate"
        else:
            upcoming = next_field(clar, (text or {}).get("question_field", ""))
            if upcoming and clar["asked"] < MAX_QUESTIONS:
                outcome = "ask"
                message = ask(clar, upcoming, text)
                pause = (reason_kind, message)
            elif upcoming or not any(known(clar, item) for item in REQUIRED):
                outcome = "escalate"
            else:
                outcome = "resume"
        if outcome == "escalate":
            message = exhaust(clar)
            pause = (reason_kind, message)
        elif outcome == "wait":
            message, pause = WAIT_MESSAGE, ("needs_logs", WAIT_MESSAGE)
        elif outcome == "resume":
            message = RESUME_MESSAGE
        draft, label = _finish(assemble(facts, text, previous, clar), text, previous)
        if kind != "text" and previous and previous.get("status") == "draft":
            # A selected option, "I don't know" or "skip" needs no model wording; keep the previous source.
            draft, label = {**draft, "source": previous.get("source", "generated"), "notice": ""}, "Ticket draft updated"
    except Cancelled:
        raise
    except Exception as exc:
        # Keep the previous valid draft. The reply is consumed so the same question is not processed twice.
        logger.warning("Ticket draft update failed", extra={"event": "ticket_draft.failed",
                                                           "error_type": type(exc).__name__})
        _store(run, None if previous else _failed(reason_kind), "Ticket draft update failed",
               clarification=copy_clarification(stored))
        return "resume"
    saved = _store(run, draft, label, base_revision=_revision(previous), clarification=clar, pause=pause,
                   message=message)
    return outcome if saved is not None else "stale"


# ---- submitted ticket ----------------------------------------------------------------------------------------------

SEVERITIES = ("Low", "Medium", "High", "Critical")
GENERIC_CATEGORIES = ("Unclassified", "Conversation", "IT Support")
OPERATOR_ESCALATION = "Operator requested support escalation."
TICKET_LIMIT = 3900  # stays below the 4,000-character limit of the ticket edit form, so the ticket remains editable


def records_draft(context, run_state):
    """A deterministic draft built only from stored records, for escalation without a valid draft."""
    clar = run_state.get("clarification")
    reason_kind = "needs_details" if clar else "escalation"
    facts = collect_facts(context, run_state, reason_kind, clar)
    return {**assemble(facts, None, None, clar), "source": "records", "notice": ""}


def escalation_reason(reason_text, clar):
    if reason_text != OPERATOR_ESCALATION:
        return reason_text
    if (clar or {}).get("exhausted"):
        return (f"Clarification stopped after {clar.get('asked', 0)} question(s) without enough information for a "
                "reliable investigation. The operator escalated the incident to the support team.")
    return "The operator escalated the incident to the support team."


def ticket_content(draft, reason_text, logs=(), next_steps=()):
    """Title, structured issue description, severity and category for a submitted ticket.
    Everything comes from the (already grounded and redacted) draft, the stored log list and the escalation reason."""
    valid = {item.split(" · ", 1)[0] for item in draft.get("available_evidence") or []}
    clean = lambda text, limit=600: _clean(text, valid, limit)  # noqa: E731
    device = draft.get("device") or "Unknown"
    references = [*(draft.get("available_evidence") or []),
                  *(f"LOG-{log_id} · {clean(name, 120)} (attached log file)" for log_id, name in logs)]
    steps = list(dict.fromkeys([*(draft.get("recommended_next_steps") or []), *(next_steps or [])]))
    sections = [
        ("Incident summary", clean(draft.get("description") or draft.get("title") or "No summary recorded.", 1500)),
        ("Affected system", clean(draft.get("affected_system") or "Unknown", 120)),
        ("Device details", clean(device + (f" · Started: {draft['started']}" if draft.get("started") else ""), 200)),
        ("Observed symptoms", draft.get("observed_symptoms") or []),
        ("Reported error messages", draft.get("reported_errors") or []),
        ("Available evidence and references", references),
        ("Missing information", draft.get("missing_information") or []),
        ("Troubleshooting attempts", draft.get("troubleshooting_attempts") or []),
        ("Recommended next steps", steps),
        ("Reason for escalation", clean(reason_text, 600)),
    ]

    def render(cap):
        parts = []
        for heading, body in sections:
            if isinstance(body, list):
                items = [clean(item, 300) for item in body if item][:cap]
                more = len([item for item in body if item]) - len(items)
                text = "\n".join(f"- {item}" for item in items) or "None recorded."
                if more > 0:
                    text += f"\n- …and {more} more"
            else:
                text = body
            parts.append(f"### {heading}\n{text}")
        return "\n\n".join(parts)

    description = render(12)
    for cap in (8, 5, 3, 1):
        if len(description) <= TICKET_LIMIT:
            break
        description = render(cap)
    if len(description) > TICKET_LIMIT:
        description = description[:TICKET_LIMIT].rsplit("\n", 1)[0] + "\n…"
    priority = draft.get("priority")
    return {"title": clean(draft.get("title") or "Support escalation", 100),
            "description": description,
            "severity": priority if priority in SEVERITIES else "Medium",
            "category": clean(draft.get("category") or "", 80),
            "revision": draft.get("revision")}
