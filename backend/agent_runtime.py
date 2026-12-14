"""Database-backed work queue, stage journal and guarded investigation transitions.

Investigation state, stages and results are persisted in the database (SQLite locally, TiDB in production). The
work itself runs on an in-process thread pool, so it is not durable: a restart interrupts running work, which is
then marked "interrupted" (never successful) and can be retried. Run exactly one application process.
"""
import logging


import os
import socket
import threading
import time

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from sqlalchemy import delete, select, update

from backend import live
from backend.agent_db import AgentExecution, AgentRun, Escalation, RunLease, Stage
from backend.agent_telemetry import recovery_events, replay_applicable
from backend.config import api_key, settings
from backend.provider import ProviderError, configured_targets
from backend.db import (Activity, Asset, Conversation, Diagnostic, Evidence, Hypothesis, Incident,
                        Investigation, LogFile, Message, Resolution, Session, Ticket, now, serialize)
from backend.diagnostics import verify_recovery
from backend.evidence import record_citations, record_provenance
from backend.observability import log_context
from backend.ticket_draft import (GENERIC_CATEGORIES, copy_clarification, escalation_reason, public_clarification,
                                  records_draft, retire, stamp, ticket_content)

logger = logging.getLogger(__name__)
BOOT_ID = f"{socket.gethostname()[:40]}-{os.getpid()}-{uuid4().hex[:8]}"
MAX_WORKERS = max(1, int(os.getenv("MAX_CONCURRENT_INVESTIGATIONS", "2")))
LEASE_TIMEOUT = timedelta(seconds=int(os.getenv("RUN_LEASE_TIMEOUT_SECONDS", "90")))
HEARTBEAT_SECONDS = int(os.getenv("RUN_HEARTBEAT_SECONDS", "20"))
executor = ThreadPoolExecutor(max_workers=MAX_WORKERS, thread_name_prefix="investigation")
AGENTS = {"intake": "Incident Intake Agent", "retrieval": "Knowledge Retrieval Agent",
          "investigation": "Investigation Agent", "diagnostic": "Diagnostic Agent", "resolution": "Resolution Agent",
          "support": "IT Support Agent"}
live.install(Session, (AgentRun, Stage, Investigation, Message, Hypothesis, Diagnostic, Resolution))


class RunError(ValueError):
    pass


class Cancelled(Exception):
    pass


# Compatibility name: the original SQLite implementation used BEGIN IMMEDIATE here.
immediate = serialize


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
            "retry_mode": state.get("retry_mode"), "ticket_draft": state.get("ticket_draft"),
            "clarification": public_clarification(state.get("clarification"))}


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
        if row.data_state.get("clarification"):
            # A full investigation answers any pending question itself; the draft and its history are kept.
            row.data_state = {**row.data_state, "clarification": copy_clarification(row.data_state["clarification"])}
    if mode != "question":
        run.state = "queued"
    db.add(Stage(investigation_id=row.id, agent="Workbench", label="Queued", detail=mode.capitalize()))
    # The lease token binds exactly one worker to this operation and prevents duplicate execution.
    token = uuid4().hex
    lease = db.get(RunLease, row.id)
    if lease is None:
        db.add(RunLease(investigation_id=row.id, token=token, owner=BOOT_ID, mode=mode, heartbeat=now()))
    else:
        lease.token, lease.owner, lease.mode, lease.heartbeat = token, BOOT_ID, mode, now()
    db.add(AgentExecution(investigation_id=row.id, mode=mode, status="queued", provider=cfg["provider"],
                          model=cfg["model"] if mode not in ("verify", "escalate") else "", owner=BOOT_ID, token=token))
    return {**cfg, "token": token}


def submit(id, mode, cfg):
    executor.submit(worker, id, mode, cfg["provider"], cfg["model"], cfg.get("token"))


def finish(db, row, state, error=None):
    run = db.get(Investigation, row.id)
    if state:
        run.state = state
    row.busy = False
    row.cancel = False
    row.data_state = {**row.data_state, "error": error}
    if error:
        db.add(Stage(investigation_id=row.id, agent="Workbench", label=state.capitalize(), detail=error))
    db.execute(delete(RunLease).where(RunLease.investigation_id == row.id))


def close_executions(db, investigation_id, status, error=None, token=None, error_type=None):
    statement = select(AgentExecution).where(AgentExecution.investigation_id == investigation_id,
                                             AgentExecution.status.in_(("queued", "running")))
    if token:
        statement = statement.where(AgentExecution.token == token)
    stamp = now()
    for execution in db.scalars(statement):
        execution.status, execution.finished, execution.error = status, stamp, error
        execution.error_type = error_type
        if execution.started:
            execution.duration_ms = int((datetime.fromisoformat(stamp) -
                                         datetime.fromisoformat(execution.started)).total_seconds() * 1000)


def _expired(heartbeat):
    try:
        return datetime.now(timezone.utc) - datetime.fromisoformat(heartbeat) > LEASE_TIMEOUT
    except (TypeError, ValueError):
        return True


def interrupt_pending(detail="Server restarted. Retry the pending operation."):
    """Mark abandoned work as interrupted.

    Work is abandoned when it has no lease, or its lease belongs to another process whose heartbeat stopped.
    Work owned by this process, or by another live process (for example during a zero-downtime deploy), is kept.
    """
    interrupted = []
    with Session.begin() as db:
        for row in db.scalars(select(AgentRun).where(AgentRun.busy.is_(True))):
            lease = db.get(RunLease, row.id)
            if lease is not None and (lease.owner == BOOT_ID or not _expired(lease.heartbeat)):
                continue
            close_executions(db, row.id, "interrupted", detail)
            finish(db, row, "interrupted", detail)
            interrupted.append(row.id)
    for id in interrupted:
        logger.warning("Interrupted abandoned investigation work", extra={"event": "agent.run.interrupted",
                                                                          "investigation_id": id})
    return interrupted


def release_owned(detail="Server stopped before the operation finished. Retry the pending operation."):
    """On shutdown, mark work owned by this process as interrupted so it is never reported as successful."""
    released = []
    with Session.begin() as db:
        for lease in db.scalars(select(RunLease).where(RunLease.owner == BOOT_ID)):
            row = db.get(AgentRun, lease.investigation_id)
            if row is not None and row.busy:
                close_executions(db, row.id, "interrupted", detail, token=lease.token)
                finish(db, row, "interrupted", detail)
                released.append(row.id)
    return released


class Supervisor:
    """Renews this process's leases and interrupts work abandoned by a crashed process."""

    def __init__(self):
        self.stop_event = threading.Event()
        self.thread = None

    def start(self):
        if self.thread is None or not self.thread.is_alive():
            self.stop_event.clear()
            self.thread = threading.Thread(target=self.loop, name="run-supervisor", daemon=True)
            self.thread.start()

    def loop(self):
        while not self.stop_event.wait(HEARTBEAT_SECONDS):
            try:
                with Session.begin() as db:
                    db.execute(update(RunLease).where(RunLease.owner == BOOT_ID).values(heartbeat=now()))
                interrupt_pending("The worker stopped responding. Retry the pending operation.")
            except Exception:
                logger.warning("Run supervisor pass failed", exc_info=True, extra={"event": "agent.supervisor_error"})

    def stop(self):
        self.stop_event.set()


supervisor = Supervisor()


def shutdown():
    supervisor.stop()
    try:
        released = release_owned()
    except Exception:
        released = []
        logger.warning("Could not release running work during shutdown", exc_info=True)
    executor.shutdown(wait=False, cancel_futures=True)
    if released:
        logger.warning("Shutdown interrupted running investigations", extra={"event": "agent.shutdown",
                                                                            "entries": len(released)})


def owns(db, id, token):
    """True while this worker's token still owns the run (it was not cancelled, interrupted or superseded)."""
    row = db.get(AgentRun, id)
    if row is None or not row.busy:
        return False
    if token is None:
        return True
    lease = db.get(RunLease, id)
    return lease is not None and lease.token == token


def worker(id, mode, provider, model, token=None):
    started = time.perf_counter()
    with Session.begin() as db:
        investigation = db.get(Investigation, id)
        incident_id = investigation.incident_id if investigation else None
        if not owns(db, id, token):
            logger.info("Skipping superseded investigation work", extra={"event": "agent.run.skipped",
                                                                         "investigation_id": id})
            return
        for execution in db.scalars(select(AgentExecution).where(AgentExecution.token == token,
                                                                 AgentExecution.status == "queued")):
            execution.status, execution.started = "running", now()
    with log_context(investigation_id=id, incident_id=incident_id, mode=mode):
        logger.info("Investigation work started", extra={"event": "agent.run.started", "provider": provider,
                                                          "model": model})
        run = Runtime(id, provider, model, token)
        try:
            if mode in ("verify", "escalate"):
                from backend.agent_flow import execute_guarded_action
                execute_guarded_action(run, mode)
            else:
                from backend.agent_flow import execute_flow
                execute_flow(run, mode)
            with Session.begin() as db:
                row = db.get(AgentRun, id)
                if row and owns(db, id, token):
                    close_executions(db, id, "succeeded", token=token)
                    finish(db, row, None)
            logger.info("Investigation work finished", extra={
                "event": "agent.run.finished", "status": "succeeded",
                "duration_ms": round((time.perf_counter() - started) * 1000)})
        except Exception as exc:
            if isinstance(exc, Cancelled):
                status, state, detail = "cancelled", "cancelled", "Run cancelled. Recorded evidence and results are still available."
            elif isinstance(exc, (RunError, ProviderError)):
                # Provider errors carry a user-safe message (rate limit, credentials, model, deadline...).
                status, state, detail = "failed", "error", str(exc)
            else:
                status, state = "failed", "error"
                message = str(exc)
                provider_errors = ("Provider rate limit reached", "Provider timed out", "Provider returned HTTP",
                                   "The provider returned", "Provider returned an unreadable")
                detail = next((message.splitlines()[0][:240] for prefix in provider_errors if message.startswith(prefix)),
                              "The agent could not complete the request. Check the provider connection and retry.")
            with Session.begin() as db:
                row = db.get(AgentRun, id)
                if row and owns(db, id, token):
                    close_executions(db, id, status, detail, token=token, error_type=type(exc).__name__)
                    if mode == "question":
                        finish(db, row, row.data_state.get("previous_state", "ready"), detail)
                    else:
                        finish(db, row, state, detail)

                else:
                    status = "superseded"
            log = logger.info if status in ("cancelled", "superseded") else logger.warning
            log("Investigation work stopped (%s)", type(exc).__name__, extra={
                "event": "agent.run.stopped", "status": status, "error_type": type(exc).__name__,
                "duration_ms": round((time.perf_counter() - started) * 1000)})


def saved_outputs(db, run_id, model):
    return [row.data() for row in db.scalars(select(model).where(model.investigation_id == run_id).order_by(model.id))]


class Runtime:
    def __init__(self, id, provider, model, token=None):
        self.id, self.provider, self.model, self.token = id, provider, model, token

    def row(self, db):
        row = db.get(AgentRun, self.id)
        if row is None or row.cancel or not owns(db, self.id, self.token):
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
        logger.info("%s · %s", AGENTS[role], label, extra={"event": "agent.stage", "agent": AGENTS[role]})

    def evidence(self, db, ids):
        return db.scalars(select(Evidence).where(Evidence.incident_id == self.incident(db).id,
                                                Evidence.id.in_(ids))).all()

    def use_evidence(self, ids):
        with Session.begin() as db:
            row = self.row(db)
            row.data_state = {**row.data_state, "evidence_ids": ids}
            record_provenance(db, self.id, self.incident(db).id, ids, AGENTS["retrieval"])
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
                       "confirmed_details": {key: slot.get("value") or slot["status"] for key, slot in
                                             (row.data_state.get("clarification") or {}).get("slots", {}).items()},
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
        message = Message(conversation_id=row.conversation_id, role="assistant", body=body[:6000])
        db.add(message)
        return message, valid

    def reply(self, body, evidence_ids=()):
        with Session.begin() as db:
            message, valid = self.add_message(db, body, evidence_ids)
            db.flush()
            record_citations(db, self.id, "follow_up", message.id, AGENTS["resolution"], True, body, cites=valid)

    def state(self):
        with Session() as db:
            return dict(self.row(db).data_state)

    def save_ticket_draft(self, draft, label, base_revision=..., clarification=None, pause=None, message=None):
        """Store a draft revision together with the clarification state and the question in one transaction.
        ``base_revision`` is the revision the update was computed from; a newer stored draft wins (returns None).
        ``draft=None`` keeps the stored draft. A failure marker never replaces a valid draft."""
        with Session.begin() as db:
            serialize(db)
            row = self.row(db)
            current = row.data_state.get("ticket_draft")
            if base_revision is not ... and (current or {}).get("revision", 0) != (base_revision or 0):
                logger.info("Stale ticket draft update ignored", extra={"event": "ticket_draft.stale",
                                                                        "investigation_id": self.id})
                return None
            if draft is None or (draft.get("status") == "failed" and (current or {}).get("status") == "draft"):
                draft = current
            elif draft.get("status") != "failed":
                draft = stamp(draft, current)
            updates = {"ticket_draft": draft}
            if clarification is not None:
                updates["clarification"] = clarification
            if pause:
                updates["question"] = pause[1]
                db.get(Investigation, self.id).state = pause[0]
            row.data_state = {**row.data_state, **updates}
            if pause or message:
                self.add_message(db, pause[1] if pause else message)
            db.add(Stage(investigation_id=self.id, agent=AGENTS["support"], label=label,
                         detail=((draft or {}).get("notice") or (draft or {}).get("title", ""))[:500]))
            return draft or {}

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
            record_citations(db, self.id, f"{key}_summary", None, AGENTS["retrieval"], True,
                             result.get("summary", ""), cites=result["evidence_ids"])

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
                saved = Hypothesis(investigation_id=self.id,
                                   payload={**hypothesis, "rank": rank, "phase": phase, "batch": batch})
                db.add(saved)
                db.flush()
                record_citations(db, self.id, "hypothesis", saved.id, AGENTS["investigation"], True,
                                 f"{hypothesis['confidence']} · {hypothesis['cause']}",
                                 supports=hypothesis["supporting_evidence"],
                                 contradicts=hypothesis["contradictory_evidence"])
            row.data_state = {**row.data_state, "summary": result["summary"], "hypothesis_batch": batch,
                              "missing_evidence": result["missing_evidence"], "candidate_actions": result.get("candidate_actions", [])}

    def save_diagnostic(self, result):
        with Session.begin() as db:
            self.row(db)
            saved = Diagnostic(investigation_id=self.id, payload=result)
            db.add(saved)
            db.add(Stage(investigation_id=self.id, agent=AGENTS["diagnostic"],
                         label=f"Simulated {result['check']} check · {result['result']}", detail=result["detail"]))
            db.flush()
            # Diagnostic checks are deterministic code over recorded evidence, not model output.
            record_citations(db, self.id, "diagnostic", saved.id, AGENTS["diagnostic"], False,
                             f"{result['check']}: {result['result']}", cites=result.get("evidence_ids", []))

    def save_recommendation(self, result):
        with Session.begin() as db:
            row = self.row(db)
            result["supporting_evidence"] = self.valid_ids(db, result["supporting_evidence"])
            proposed = Resolution(investigation_id=self.id, payload={"kind": "recommendation", **result})
            db.add(proposed)
            db.flush()
            record_citations(db, self.id, "recommendation", proposed.id, AGENTS["resolution"], True,
                             result["recommendation"], supports=result["supporting_evidence"])
            # Keep the public run state compact while retaining the full proposal in Resolution.
            public_result = {
                key: value for key, value in result.items()
                if key not in ("solution_comparisons", "viable_causes")
            }
            row.data_state = {
                **row.data_state,
                "proposal": {"id": proposed.id, **public_result},
                "approval": None,
                "verification": None,
            }
            draft = row.data_state.get("ticket_draft")
            if result["disposition"] != "request_logs":
                # Enough evidence now: the draft is kept, with its history, but marked no longer required.
                if draft and draft.get("status") == "draft":
                    row.data_state = {**row.data_state, "ticket_draft": stamp(retire(draft), draft)}
                if row.data_state.get("clarification"):
                    row.data_state = {**row.data_state,
                                      "clarification": copy_clarification(row.data_state["clarification"])}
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
            serialize(db)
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
                db.flush()
                record_provenance(db, self.id, incident.id, ids, AGENTS["resolution"])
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
            verification = Resolution(investigation_id=self.id, payload={"kind": "verification", **check})
            db.add(verification)
            db.flush()
            record_citations(db, self.id, "verification", verification.id, AGENTS["resolution"], False,
                             f"{check['result']}: {check['detail']}", cites=ids)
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
        # Records-based fallback, built before the locked transaction, for when no valid draft exists.
        try:
            fallback = records_draft(self.context(include_results=True), self.state())
        except Cancelled:
            raise
        except Exception as exc:
            logger.warning("Records draft unavailable for escalation", extra={
                "event": "ticket_draft.failed", "error_type": type(exc).__name__})
            fallback = None
        with Session.begin() as db:
            serialize(db)
            row = self.row(db)
            incident = self.incident(db)
            link = db.get(Escalation, incident.id)
            state = row.data_state
            existing_ticket = db.get(Ticket,state.get("origin_ticket")) if state.get("origin_ticket") else None
            # The latest draft revision is read inside this transaction, so submission always uses the newest one.
            draft = state.get("ticket_draft")
            if not draft or draft.get("status") != "draft":
                draft = fallback or {"title": incident.title, "description": incident.description,
                                     "priority": incident.severity, "category": incident.category}
            logs = [(row_id, name) for row_id, name in db.execute(
                select(LogFile.id, LogFile.name).where(LogFile.incident_id == incident.id).order_by(LogFile.id))]
            # Logs stay linked through the incident; the ticket only references them, nothing is copied.
            content = ticket_content(draft, escalation_reason(reason, state.get("clarification")), logs, next_steps)
            category = content["category"]
            if category and incident.category in GENERIC_CATEGORIES:
                incident.category = category
            trace = f"Category: {category or incident.category}" + (
                f" · Ticket draft revision {content['revision']}" if content["revision"] else " · Built from incident records")
            if link:
                ticket = db.get(Ticket, link.ticket_id)
            elif existing_ticket and existing_ticket.incident_id == incident.id:
                # A ticket the operator created keeps its own issue text; the escalation details are added to it.
                ticket = existing_ticket
                ticket.status = "Escalated"
                ticket.title = ticket.title or content["title"]
                ticket.summary = "\n\n".join(part for part in [ticket.summary, trace, content["description"]] if part)
                db.add(Escalation(id=incident.id,ticket_id=ticket.id))
            else:
                hypotheses = [item["payload"] for item in saved_outputs(db, self.id, Hypothesis)
                              if item["payload"].get("batch") == state.get("hypothesis_batch")]
                diagnostics = saved_outputs(db, self.id, Diagnostic)[-12:]
                parts = [trace,
                         "Hypotheses: " + ("; ".join(f"{x['confidence']} · {x['cause']}" for x in hypotheses) or "None"),
                         "Diagnostics: " + ("; ".join(f"{x['payload'].get('check')}: {x['payload'].get('result')}"
                                                      for x in diagnostics) or "None")]
                team_category = (category or incident.category).lower()
                ticket = Ticket(incident_id=incident.id, title=content["title"], severity=content["severity"],
                                description=content["description"], status="Open",
                                team="Network Operations" if team_category == "vpn" else "Service Desk",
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
