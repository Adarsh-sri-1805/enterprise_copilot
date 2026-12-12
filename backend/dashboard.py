"""Dashboard summaries and matching record drill-downs."""
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select

from backend.agent_db import AgentRun
from backend.db import Activity, Incident, Investigation, Resolution, Ticket
from backend.ticket_jobs import TicketJob, detail

CLOSED = {"Closed", "Resolved"}
WAITING = {"Waiting", "Awaiting Action", "Awaiting Information"}
SEVERITY = {"Critical": 1, "High": 2, "Medium": 3, "Low": 4}
METRICS = {"total", "active", "urgent", "pending", "awaiting", "resolved", "rate", "average", "investigations"}


def points(values):
    return [{"label": key, "count": value} for key, value in values.items()]


def timestamp(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def snapshot(db, days, *, metric=None, offset=0):
    today = datetime.now(timezone.utc).date()
    start = (today - timedelta(days=days-1)).isoformat() if days else ""
    incidents = {i.id: i for i in db.scalars(select(Incident).where(Incident.category != "Conversation"))}
    cohort = [i for i in incidents.values() if i.created[:10] >= start]
    resolved = [i for i in cohort if i.status == "Resolved"]
    resolution_events = db.execute(select(Activity.incident_id, Activity.created, Activity.event).where(
        (Activity.event.in_(["Incident resolved with verified telemetry", "Incident resolved by explicit operator confirmation"]))
        | Activity.event.like("Status changed from % to Resolved")
    ).order_by(Activity.created, Activity.id)).all()
    last_resolution = {row.incident_id: row.created for row in resolution_events}
    hours = {i.id: (timestamp(last_resolution[i.id])-timestamp(i.created)).total_seconds()/3600
             for i in resolved if i.id in last_resolution and last_resolution[i.id] >= i.created}
    latest_activity = dict(db.execute(select(Activity.incident_id, func.max(Activity.created))
                                     .where(Activity.incident_id.is_not(None)).group_by(Activity.incident_id)).all())
    tickets = [detail(ticket, job) for ticket, job in db.execute(
        select(Ticket, TicketJob).outerjoin(TicketJob, Ticket.id == TicketJob.id))]
    pending = [t for t in tickets if t["status"] not in CLOSED]
    active = [i for i in incidents.values() if i.status != "Resolved"]
    runs = db.execute(select(Investigation, AgentRun).join(AgentRun)
                      .where(AgentRun.busy.is_(True), AgentRun.data_state["retry_mode"].as_string().in_(
                          ["investigate", "alternative", "verify"]))
                      .order_by(Investigation.id.desc())).all()
    proposals = {}
    outcomes = db.execute(select(Resolution, Investigation, AgentRun).join(
        Investigation, Investigation.id == Resolution.investigation_id).outerjoin(
        AgentRun, AgentRun.id == Investigation.id).where(
        Resolution.payload["kind"].as_string() == "recommendation").order_by(Resolution.id.desc())).all()
    for output, run, state in outcomes:
        if run.incident_id not in proposals and output.payload.get("disposition") == "recommend":
            proposals[run.incident_id] = (output, state)
    urgent_tickets = [t for t in pending if t["priority"] <= 2]
    incident_priorities = {}
    for ticket in pending:
        id = ticket["incident_id"]
        incident_priorities[id] = min(ticket["priority"], incident_priorities.get(id, 4))
    urgent_linked = {t["incident_id"] for t in urgent_tickets}

    def issue(i):
        saved = proposals.get(i.id)
        update = max(i.created, latest_activity.get(i.id, ""), saved[0].created if saved else "")
        action = {"Investigating": "Review investigation", "Awaiting Confirmation": "Review and confirm the proposed action",
                  "Escalated": "Review support handoff", "Resolved": "View incident report"}.get(i.status, "Review incident")
        if saved and i.status == "Awaiting Confirmation":
            action = saved[0].payload["recommendation"]
        return {"title": i.title, "target": "incidents", "id": i.id, "service": i.asset_id or i.category,
                "priority": min(SEVERITY.get(i.severity, 4), incident_priorities.get(i.id, 4)),
                "status": i.status, "updated": update, "action": action}

    def ticket_issue(t):
        i = incidents.get(t["incident_id"])
        result = t.get("analysis") or {}
        return {"title": t["title"], "target": "tickets", "id": t["id"], "service": (i.asset_id or i.category) if i else t["team"],
                "priority": t["priority"], "status": t["status"], "updated": t["updated"],
                "action": result.get("recommendation") or result.get("next_action") or "Review ticket"}

    def ordered(rows):
        return sorted(rows, key=lambda row: (row["priority"], row["status"] not in WAITING | {"Awaiting Confirmation"},
                                             -timestamp(row["updated"]).timestamp()))

    def running(run, state):
        return {**issue(incidents[run.incident_id]), "id": state.conversation_id, "target": "copilot",
                "status": "Queued" if run.state == "queued" else "In progress", "action": "Open AI Assistant"}

    underway = [running(r, s) for r, s in runs if r.incident_id in incidents]
    urgent = ordered([ticket_issue(t) for t in urgent_tickets] +
                     [issue(i) for i in active if i.id not in urgent_linked and SEVERITY.get(i.severity, 4) <= 2])
    awaiting = [t for t in pending if t["status"] in WAITING]
    if metric:
        records = {
            "total": lambda: map(issue, cohort), "active": lambda: ordered(map(issue, active)),
            "urgent": lambda: urgent, "pending": lambda: ordered(map(ticket_issue, pending)),
            "awaiting": lambda: ordered(map(ticket_issue, awaiting)),
            "resolved": lambda: map(issue, resolved), "rate": lambda: map(issue, cohort),
            "average": lambda: (dict(issue(i), hours=round(hours[i.id], 2)) for i in resolved if i.id in hours),
            "investigations": lambda: underway,
        }
        rows = list(records[metric]())
        return {"rows": rows[offset:offset+30], "total": len(rows)}
    trends = Counter(i.created[:10] for i in cohort)
    closings = Counter(row.created[:10] for row in resolution_events if row.incident_id in incidents and row.created[:10] >= start)
    duration_days = defaultdict(list)
    for id, value in hours.items():
        day = last_resolution[id][:10]
        if day >= start:
            duration_days[day].append(value)
    selected_tickets = [t for t in tickets if t["created"][:10] >= start]
    recommendations = []
    for id, (output, state) in proposals.items():
        if id not in incidents or incidents[id].status == "Resolved":
            continue
        recommendations.append({**issue(incidents[id]), "action": output.payload["recommendation"], "updated": output.created,
                                **({"target": "copilot", "id": state.conversation_id} if state else {})})
    for t in pending:
        if (t.get("analysis") or {}).get("recommendation") and t["incident_id"] not in proposals:
            recommendations.append(ticket_issue(t))
    verified = {}
    for row in reversed(resolution_events):
        if (row.event == "Incident resolved with verified telemetry" and row.incident_id in incidents
                and incidents[row.incident_id].status == "Resolved"
                and row.created == last_resolution.get(row.incident_id) and row.incident_id not in verified):
            verified[row.incident_id] = {**issue(incidents[row.incident_id]), "updated": row.created, "action": "View verification record"}
    analysis = ordered(ticket_issue(t) for t in pending if t.get("analysis_state") in {"queued", "running"})
    return {
        "metrics": {"total": len(cohort), "active": len(active), "urgent": len(urgent), "pending": len(pending),
                    "awaiting": len(awaiting), "resolved": len(resolved),
                    "rate": round(100*len(resolved)/len(cohort), 1) if cohort else None,
                    "average": round(sum(hours.values())/len(hours), 2) if hours else None,
                    "investigations": len(underway)},
        "issues": ordered(map(issue, active))[:12],
        "recent_incidents": [issue(i) for i in sorted(cohort, key=lambda row: row.created, reverse=True)[:6]],
        "recent_tickets": [ticket_issue(t) for t in sorted(selected_tickets, key=lambda row: row["updated"], reverse=True)[:6]],
        "priority_tickets": ordered(map(ticket_issue, urgent_tickets))[:8],
        "investigations": underway[:6], "analysis": analysis[:6],
        "escalation": ordered([issue(i) for i in active if i.status == "Escalated"])[:6],
        "recommendations": sorted(recommendations, key=lambda row: row["updated"], reverse=True)[:6],
        "recoveries": list(verified.values())[:6],
        "activity": [a.data() for a in db.scalars(select(Activity).order_by(Activity.id.desc()).limit(8))],
        "charts": {"incidents": points(dict(sorted(trends.items()))),
                   "categories": points(Counter(i.category for i in cohort)),
                   "priorities": points(dict(sorted(Counter("P"+str(t["priority"]) for t in selected_tickets).items()))),
                   "ticket_status": points(Counter(t["status"] for t in selected_tickets)),
                   "resolutions": points(dict(sorted(closings.items()))),
                   "resolution_time": points({key: round(sum(values)/len(values), 2)
                                              for key, values in sorted(duration_days.items())}) if len(duration_days) >= 2 else []},
    }

