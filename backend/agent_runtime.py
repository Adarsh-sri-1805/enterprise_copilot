"""SQLite-backed work queue, stage journal and guarded investigation transitions."""
import logging
import traceback
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

from sqlalchemy import select, text

from backend.agent_db import AgentRun, Escalation, Stage
from backend.agent_telemetry import recovery_events, replay_applicable
from backend.config import api_key, settings
from backend.provider import ProviderError, configured_targets
from backend.db import (Activity, Asset, Conversation, Diagnostic, Evidence, Hypothesis, Incident,
                        Investigation, LogFile, Message, Resolution, Session, Ticket, now)
from backend.diagnostics import verify_recovery

logger = logging.getLogger(__name__)
executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="investigation")
AGENTS = {role: "Investigation and Resolution Agent" for role in
          ("intake","retrieval","investigation","diagnostic","resolution")}
AGENTS["support"] = "IT Support Agent"

class RunError(ValueError):
    pass


class Cancelled(Exception):
    pass


def immediate(db):
    db.execute(text("BEGIN IMMEDIATE"))


def ensure_run(db, conversation):
    row = db.scalar(select(AgentRun).where(AgentRun.conversation_id == conversation.id))
    if row is None:
        investigation = Investigation(incident_id=conversation.incident_id, state="ready")
        db.add(investigation)
        db.flush()
        row = AgentRun(id=investigation.id, conversation_id=conversation.id, data_state={})
        db.add(row)
        db.flush()
    return row


def public_run(db, row):
    if row is None:
        return None
    state = row.data_state
    return {"id": row.id, "conversation_id": row.conversation_id, "busy": row.busy, "cancel_requested": row.cancel,
            "state": db.get(Investigation, row.id).state,
            "error": state.get("error"), "proposal": state.get("proposal"),
            "approval": state.get("approval"), "verification": state.get("verification"),
            "ticket_id": state.get("ticket_id"), "intake": state.get("intake"),
            "summary": state.get("summary"), "question": state.get("question"),
            "retry_mode": state.get("retry_mode")}


def queue(db, row, mode):
    if row.busy:
        raise RunError("This conversation already has work in progress.")
    incident_id = db.get(Investigation, row.id).incident_id
    active = db.scalar(select(AgentRun.id).join(Investigation).where(
        Investigation.incident_id == incident_id, AgentRun.id != row.id, AgentRun.busy.is_(True)
    ).limit(1))
    if active:
        raise RunError("Another conversation is already investigating this incident.")
    cfg = settings(db)
    if mode not in ("verify", "escalate") and not configured_targets(cfg, fast=mode=="question"):
        raise RunError("Configure Gemini or Groq with a model and API key in Settings to run the investigation.")
    row.busy, row.cancel = True, False
    run = db.get(Investigation, row.id)
    previous = run.state
    row.data_state = {**row.data_state, "previous_state": previous, "retry_mode": mode,
                      "error": None, "question": None if mode == "investigate" else row.data_state.get("question")}
    if mode == "investigate":
        row.data_state = {**row.data_state,"proposal":None,"approval":None,"verification":None}
    if mode != "question":
        run.state = "queued"
    db.add(Stage(investigation_id=row.id, agent="Workbench", label="Queued", detail=mode.capitalize()))
    return cfg


def submit(id, mode, cfg):
    executor.submit(worker, id, mode, cfg["provider"], cfg["model"])


def interrupt_pending():
    with Session.begin() as db:
        for row in db.scalars(select(AgentRun).where(AgentRun.busy.is_(True))):
            finish(db, row, "interrupted", "Server restarted. Retry the pending operation.")


def finish(db, row, state, error=None):
    run = db.get(Investigation, row.id)
    if state:
        run.state = state
    row.busy = False
    row.cancel = False
    row.data_state = {**row.data_state, "error": error}
    if error:
        db.add(Stage(investigation_id=row.id, agent="Workbench", label=state.capitalize(), detail=error))


def worker(id, mode, provider, model):
    run = Runtime(id, provider, model)
    try:
        if mode in ("verify", "escalate"):
            from backend.agent_flow import execute_guarded_action
            execute_guarded_action(run, mode)
        else:
            from backend.agent_flow import execute_flow
            execute_flow(run, mode)
        with Session.begin() as db:
            row = db.get(AgentRun, id)
            if row:
                finish(db, row, None)
    except Exception as exc:
        if isinstance(exc, Cancelled):
            state, detail = "cancelled", "Run cancelled. Recorded evidence and results are still available."
        elif isinstance(exc, (RunError, ProviderError)):
            state, detail = "error", str(exc)
        else:
            state = "error"
            message = str(exc)
            provider_errors = ("Provider rate limit reached", "Provider timed out", "Provider returned HTTP",
                               "The provider returned", "Provider returned an unreadable")
            detail = next((message.splitlines()[0][:240] for prefix in provider_errors if message.startswith(prefix)),
                          "The agent could not complete the request. Check the provider connection and retry.")
            frame = traceback.extract_tb(exc.__traceback__)[-1]
            logger.warning("Investigation %s stopped (%s at %s:%s)", id, type(exc).__name__, frame.name, frame.lineno)
        with Session.begin() as db:
            row = db.get(AgentRun, id)
            if row:
                if mode == "question":
                    finish(db, row, row.data_state.get("previous_state", "ready"), detail)
                else:
                    finish(db, row, state, detail)


def saved_outputs(db, run_id, model):
    return [row.data() for row in db.scalars(select(model).where(model.investigation_id == run_id).order_by(model.id))]


class Runtime:
    def __init__(self, id, provider, model):
        self.id, self.provider, self.model = id, provider, model

    def row(self, db):
        row = db.get(AgentRun, self.id)
        if row is None or row.cancel:
            raise Cancelled
        return row

    def incident(self, db):
        row = db.get(Investigation, self.id)
        if not row:
            raise Cancelled
        return db.get(Incident, row.incident_id)

    @property
    def evidence_ids(self):
        with Session() as db:
            return self.row(db).data_state.get("evidence_ids", [])

    def check_cancelled(self):
        with Session() as db:
            self.row(db)

    def stage(self, role, label, detail=""):
        with Session.begin() as db:
            self.row(db)
            investigation = db.get(Investigation, self.id)
            if investigation.state == "queued":
                investigation.state = "running"
            db.add(Stage(investigation_id=self.id, agent=AGENTS[role], label=label, detail=detail))

    def evidence(self, db, ids):
        return db.scalars(select(Evidence).where(Evidence.incident_id == self.incident(db).id,
                                                Evidence.id.in_(ids))).all()

    def use_evidence(self, ids):
        with Session.begin() as db:
            row = self.row(db)
            row.data_state = {**row.data_state, "evidence_ids": ids}
            return self.compact_evidence(db, ids)

    def compact_evidence(self, db, ids):
        rank = {"incident": 0, "asset": 0, "pattern": 1, "operator note": 2, "log": 3,
                "knowledge": 4, "historical": 5, "recovery": 6}
        rows = sorted(self.evidence(db, ids), key=lambda item: (
            rank.get(item.kind, 9), item.kind == "log" and item.content.get("level") == "INFO", -item.relevance))
        counts = {}
        result = []
        for row in rows:
            counts[row.kind] = counts.get(row.kind, 0) + 1
            if counts[row.kind] > (12 if row.kind == "log" else 5):
                continue
            content = {key: value[:670] if isinstance(value, str) else value for key, value in row.content.items()}
            result.append({"id": row.id, "kind": row.kind, "source": row.source, "content": content})
        return result

    def context(self, include_results=False):
        with Session() as db:
            row = self.row(db)
            item = self.incident(db)
            asset = db.get(Asset, item.asset_id) if item.asset_id else None
            messages = list(db.scalars(select(Message).where(Message.conversation_id == row.conversation_id)
                                       .order_by(Message.id.desc()).limit(8)))
            context = {"incident": item.data(), "asset": asset.data() if asset else None,
                       "attached_logs": bool(item.synthetic or db.scalar(select(LogFile.id).where(
                           LogFile.incident_id == item.id).limit(1))),
                       "conversation": [{"role": m.role, "body": m.body[:1200]} for m in reversed(messages)],
                       "intake": row.data_state.get("intake"),
                       "evidence": self.compact_evidence(db, row.data_state.get("evidence_ids", []))}
            if include_results:
                hypotheses = saved_outputs(db, self.id, Hypothesis)
                latest = row.data_state.get("hypothesis_batch")
                context.update(summary=row.data_state.get("summary"),
                               hypotheses=[x["payload"] for x in hypotheses if x["payload"].get("batch") == latest],
                               diagnostics=[x["payload"] for x in saved_outputs(db, self.id, Diagnostic)[-8:]],
                               proposal=row.data_state.get("proposal"), verification=row.data_state.get("verification"))
            return context

    def record_intake(self, data):
        with Session.begin() as db:
            row = self.row(db)
            incident = self.incident(db)
            if not incident.synthetic and (incident.title == "Reported from Copilot" or incident.category == "Conversation"):
                incident.title, incident.category, incident.severity = data["title"], data["category"], data["severity"]
                db.get(Conversation, row.conversation_id).title = data["title"]
            if incident.status not in ("Resolved", "Escalated"):
                incident.status = "Investigating"
            row.data_state = {**row.data_state, "intake": data, "proposal": None,
                              "approval": None, "verification": None}

    def valid_ids(self, db, ids):
        allowed = set(self.row(db).data_state.get("evidence_ids", []))
        candidates = list(dict.fromkeys(id for id in ids if id in allowed))[:24]
        valid = {row.id for row in self.evidence(db, candidates)}
        return [id for id in candidates if id in valid]

    def add_message(self, db, body, evidence_ids=()):
        row = self.row(db)
        # Discard arbitrary or stale IDs embedded in generated prose.
        import re
        valid = self.valid_ids(db, list(evidence_ids))
        body = re.sub(r"\bEV-[A-Za-z0-9-]+\b", lambda match: match[0] if match[0] in valid else "[unverified citation]", body)
        if valid:
            body += "\n\nEvidence: " + ", ".join(valid)
        db.add(Message(conversation_id=row.conversation_id, role="assistant", body=body[:6000]))

    def reply(self, body, evidence_ids=()):
        with Session.begin() as db:
            self.add_message(db, body, evidence_ids)

    def pause(self, state, question):
        with Session.begin() as db:
            row = self.row(db)
            row.data_state = {**row.data_state, "question": question}
            db.get(Investigation, self.id).state = state
            self.add_message(db, question)

    def save_summary(self, key, result):
        with Session.begin() as db:
            row = self.row(db)
            result["evidence_ids"] = self.valid_ids(db, result["evidence_ids"])
            row.data_state = {**row.data_state, key: result}

    def save_hypotheses(self, result, phase):
        from uuid import uuid4
        batch = uuid4().hex
        with Session.begin() as db:
            row = self.row(db)
            hypotheses = result["hypotheses"]
            for rank, hypothesis in enumerate(hypotheses, 1):
                for key in ("supporting_evidence", "contradictory_evidence"):
                    hypothesis[key] = self.valid_ids(db, hypothesis[key])
                if not hypothesis["supporting_evidence"]:
                    hypothesis["confidence"] = "Low"
                db.add(Hypothesis(investigation_id=self.id,
                                  payload={**hypothesis, "rank": rank, "phase": phase, "batch": batch}))
            row.data_state = {**row.data_state, "summary": result["summary"], "hypothesis_batch": batch,
                              "missing_evidence": result["missing_evidence"], "candidate_actions": result.get("candidate_actions", [])}

    def save_diagnostic(self, result):
        with Session.begin() as db:
            self.row(db)
            db.add(Diagnostic(investigation_id=self.id, payload=result))
            db.add(Stage(investigation_id=self.id, agent=AGENTS["diagnostic"],
                         label=f"Simulated {result['check']} check · {result['result']}", detail=result["detail"]))

    def save_recommendation(self, result):
        with Session.begin() as db:
            row = self.row(db)
            result["supporting_evidence"] = self.valid_ids(db, result["supporting_evidence"])
            proposed = Resolution(investigation_id=self.id, payload={"kind": "recommendation", **result})
            db.add(proposed)
            db.flush()
            row.data_state = {**row.data_state, "proposal": {"id": proposed.id, **{k:v for k,v in result.items() if k not in ("solution_comparisons", "viable_causes")}},
                              "approval": None, "verification": None}
            disposition = result["disposition"]
            if disposition == "request_logs":
                question = result["reason"] + "\n" + "\n".join(result["next_steps"])
                row.data_state = {**row.data_state, "question": question}
                self.add_message(db, question, result["supporting_evidence"])
                db.get(Investigation, self.id).state = "needs_logs"
            elif disposition == "recommend":
                self.add_message(db, "A recommended action is ready for review below.")
                db.get(Investigation, self.id).state = "awaiting_approval"
                self.incident(db).status = "Awaiting Confirmation"
        return disposition

    def verify(self):
        with Session.begin() as db:
            immediate(db)
            row = self.row(db)
            incident = self.incident(db)
            approval = row.data_state.get("approval")
            proposal = row.data_state.get("proposal")
            if not approval or not proposal or approval["proposal_id"] != proposal["id"]:
                raise RunError("Approve or confirm completion of a recommendation before verifying recovery.")
            simulated = approval["kind"] == "simulated"
            applied = datetime.fromisoformat(approval["timestamp"])
            matched = not simulated or replay_applicable(db, incident, proposal.get("simulation_actions", []))
            events = recovery_events(db, incident, applied, simulated) if matched else []
            # Demo observations are replayed relative to the recorded simulated action.
            if simulated and events:
                applied = datetime.fromisoformat(events[0].timestamp) - timedelta(seconds=1)
            ids = []
            if events:
                import hashlib
                selected = [event for event in events if event.event in {"TUNNEL_UP", "ACCESS_OK", "RECOVERY_OK"}
                            or event.connection == "disconnected" or event.level in ("WARN", "ERROR", "CRITICAL")]
                if events[-1] not in selected:
                    selected.append(events[-1])
                for event in selected[:24]:
                    key = hashlib.sha256(f"{self.id}:{approval['timestamp']}:{event.id}".encode()).hexdigest()[:20]
                    evidence_id = "EV-" + key
                    ids.append(evidence_id)
                    db.merge(Evidence(id=evidence_id, incident_id=incident.id, kind="recovery",
                                      source=f"LOG-{event.file_id}/{event.id}", content=event.data(),
                                      timestamp=event.timestamp, relevance=1))
            check = verify_recovery(events, incident.asset_id, applied, ids).model_dump()
            check["simulated"] = simulated
            check["detail"] = ("Recovery verified from a reconnect, internal access and five minutes of stable telemetry."
                               if check["result"] == "pass" else
                               "Recovery telemetry did not confirm stability. Upload fresh post-action telemetry or escalate."
                               if events else "No fresh post-action telemetry is available. Upload logs or explicitly confirm recovery.")
            if not matched:
                check.update(result="fail", detail="The simulated action did not address all observed fault signals. "
                                                  "The recovery telemetry was not applied.")
            db.add(Diagnostic(investigation_id=self.id, payload={"kind": "verification", **check}))
            db.add(Resolution(investigation_id=self.id, payload={"kind": "verification", **check}))
            row.data_state = {**row.data_state, "verification": check,
                              "evidence_ids": list(dict.fromkeys([*row.data_state.get("evidence_ids", []), *ids]))}
            verified = check["result"] == "pass"
            if verified:
                incident.status = "Resolved"
            db.get(Investigation, self.id).state = "resolved" if verified else "recovery_failed"
            self.add_message(db, check["detail"], ids)
            db.add(Stage(investigation_id=self.id, agent=AGENTS["resolution"],
                         label="Recovery verification · " + check["result"], detail=check["detail"]))
            if verified:
                db.add(Activity(incident_id=incident.id, event="Incident resolved with verified telemetry"))
            return check

    def escalate(self, reason, next_steps=()):
        with Session.begin() as db:
            immediate(db)
            row = self.row(db)
            incident = self.incident(db)
            link = db.get(Escalation, incident.id)
            state = row.data_state
            existing_ticket = db.get(Ticket,state.get("origin_ticket")) if state.get("origin_ticket") else None
            if link:
                ticket = db.get(Ticket, link.ticket_id)
            elif existing_ticket and existing_ticket.incident_id == incident.id:
                ticket = existing_ticket
                ticket.status = "Escalated"
                ticket.summary = "\n".join([ticket.summary,reason,*next_steps]).strip()
                db.add(Escalation(id=incident.id,ticket_id=ticket.id))
            else:
                hypotheses = [item["payload"] for item in saved_outputs(db, self.id, Hypothesis)
                              if item["payload"].get("batch") == state.get("hypothesis_batch")]
                diagnostics = saved_outputs(db, self.id, Diagnostic)[-12:]
                attempts = [item["payload"] for item in saved_outputs(db, self.id, Resolution)
                            if item["payload"].get("kind") in ("action", "verification")]
                evidence = self.compact_evidence(db, state.get("evidence_ids", []))
                service = (state.get("intake") or {}).get("service", incident.category)
                parts = [f"Service: {service}. Device: {incident.asset_id or 'Unassigned'}.", incident.description,
                         "Hypotheses: " + "; ".join(f"{x['confidence']} · {x['cause']}" for x in hypotheses),
                         "Evidence: " + "; ".join(f"{x['id']} {x['source']}" for x in evidence),
                         "Diagnostics: " + "; ".join(f"{x['payload'].get('check')}: {x['payload'].get('result')}" for x in diagnostics),
                         "Attempts: " + "; ".join(str(x.get("action") or x.get("result")) for x in attempts),
                         "Next steps: " + "; ".join(next_steps or ["Review the evidence and obtain fresh device and gateway logs."])]
                ticket = Ticket(incident_id=incident.id, severity=incident.severity, description=reason[:4000],
                                status="Open", team="Network Operations" if incident.category.lower() == "vpn" else "Service Desk",
                                summary="\n".join(parts))
                db.add(ticket)
                db.flush()
                db.add(Escalation(id=incident.id, ticket_id=ticket.id))
                db.add(Activity(incident_id=incident.id, event=f"Local support ticket TKT-{ticket.id:04d} created"))
                self.add_message(db, f"Escalated to {ticket.team}. Local support ticket TKT-{ticket.id:04d}.")
            incident.status = "Escalated"
            row.data_state = {**row.data_state, "ticket_id": ticket.id}
            db.get(Investigation, self.id).state = "escalated"
            db.add(Stage(investigation_id=self.id, agent=AGENTS["resolution"], label="Escalated to local support", detail=reason))
            return {"ticket_id": ticket.id}

