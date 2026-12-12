"""Operator-facing PDF drawn from persisted incident outcomes."""
import html
import io
import re

from sqlalchemy import select

from backend.db import Asset, Evidence, Ticket


def build_pdf(db, incident, runs):
    import pymupdf  # Imported on demand to keep the API's baseline memory low.

    asset = db.get(Asset, incident.asset_id) if incident.asset_id else None
    tickets = db.scalars(select(Ticket).where(Ticket.incident_id==incident.id).order_by(Ticket.id)).all()
    resolutions = sorted((row for run in runs for row in run["resolutions"]),key=lambda row:row["id"])
    notes = {}
    for row in resolutions:
        if row["payload"].get("kind") in ("operator_notes","operator_closure"):
            notes.update({k:v for k,v in row["payload"].items() if k in ("root_cause","corrective_action","recovery","confirmed_at")})
    proposal = next((run["proposal"] for run in runs if run.get("proposal")),None) or {}
    verification = next((run["verification"] for run in runs if run.get("verification")),None) or {}
    summary = next((run["summary"] for run in runs if run.get("summary")),None)
    service = next(((run.get("intake") or {}).get("service") for run in runs if (run.get("intake") or {}).get("service")),incident.category)
    cause = notes.get("root_cause") or proposal.get("likely_issue")
    applied = next((row["payload"].get("action") for row in reversed(resolutions)
                    if row["payload"].get("kind")=="action" and row["payload"].get("confirmation") in ("approve","manual_complete")),None)
    action = notes.get("corrective_action") or applied or proposal.get("recommendation")
    sources=set()
    ids=proposal.get("supporting_evidence",[])
    if ids:
        for row in db.scalars(select(Evidence).where(Evidence.incident_id==incident.id,
                             Evidence.id.in_(ids),Evidence.kind=="knowledge")):
            title=row.content.get("title")
            if title:
                sources.add(f"{title} · {row.content.get('source') or 'Document'}")

    def clean(value):
        return html.escape(re.sub(r"\bEV-[a-f0-9]{20}\b","source record",str(value)))

    def section(title, values):
        return f"<h2>{clean(title)}</h2>"+"".join(f"<p>{clean(value)}</p>" for value in values if value)

    out = f"<h1>INC-{incident.id:04d} · {clean(incident.title)}</h1>"
    out += section("Incident overview",[incident.description,f"Service: {service} · Severity: {incident.severity} · Status: {incident.status}",
                   f"Device: {asset.id} ({asset.os})" if asset else "Device: Unassigned",
                   f"Opened: {incident.created}",f"Reported event: {incident.occurred}" if incident.occurred else "",
                   "Business impact: no separate impact assessment recorded."])
    if summary and summary.strip()!=incident.description.strip():
        out += section("Investigation summary",[summary])
    if cause:
        out += section("Root cause",[("Operator-reported: " if notes.get("root_cause") else "Suspected: ")+cause])
    diagnostics=[]
    seen=set()
    for run in runs:
        for row in reversed(run["diagnostics"]):
            value=row["payload"]
            name=value.get("check")
            if name and name not in seen:
                seen.add(name)
                diagnostics.append(f"{name}: {value.get('result','recorded')}. {value.get('detail','')}")
    if diagnostics:
        out += section("Checks on recorded evidence",diagnostics[:6])
    if action:
        out += section("Corrective action",[("Operator-reported: " if notes.get("corrective_action") else "Action recorded: " if applied else "Recommended: ")+action,
                      *(proposal.get("steps",[]) if not notes.get("corrective_action") else [])])
    recovery_label = {"pass":"Telemetry-verified", "user-confirmed":"Operator-confirmed",
                      "reported":"Reported recovery", "fail":"Recovery check failed",
                      "inconclusive":"Recovery not verified"}.get(verification.get("result"),"Recovery verification not recorded")
    out += section("Recovery",[recovery_label,verification.get("detail") or notes.get("recovery"),
                               "Simulated recovery" if verification.get("simulated") else "",
                               f"Operator confirmed at: {notes['confirmed_at']}" if notes.get("confirmed_at") else ""])
    if tickets:
        out += section("Associated support tickets",[f"TKT-{t.id:04d} · {t.status} · {t.team}" for t in tickets])
    if incident.status=="Escalated":
        out += section("Escalation",[proposal.get("reason") or "Review the associated support ticket for the handoff."])
    if sources:
        out += section("Relevant sources",sorted(sources))
    story=pymupdf.Story(html=out,user_css="""
        body {font-family:sans-serif; font-size:10pt; color:#203247;}
        h1 {font-size:20pt; color:#173e73;} h2 {font-size:13pt;color:#173e73;margin-top:14pt;}
        p {margin:4pt 0 7pt;white-space:pre-wrap;}
    """)
    buffer=io.BytesIO()
    writer=pymupdf.DocumentWriter(buffer)
    page=pymupdf.paper_rect("a4")
    more=True
    while more:
        device=writer.begin_page(page)
        more,_=story.place(page+(42,42,-42,-42))
        story.draw(device)
        writer.end_page()
    writer.close()
    return buffer.getvalue()

