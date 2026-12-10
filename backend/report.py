"""Downloadable incident report drawn from stored investigation records."""
import html
import json

import pymupdf
from sqlalchemy import select

from backend.db import Asset, Evidence, Ticket


def build_pdf(db, incident, runs):
    asset = db.get(Asset, incident.asset_id) if incident.asset_id else None
    evidence = db.scalars(select(Evidence).where(Evidence.incident_id == incident.id).order_by(Evidence.timestamp)).all()
    tickets = db.scalars(select(Ticket).where(Ticket.incident_id == incident.id).order_by(Ticket.id)).all()

    def esc(value):
        return html.escape(str(value))

    def section(title, paragraphs):
        return f"<h2>{esc(title)}</h2>" + "".join(f"<p>{esc(p)}</p>" for p in paragraphs)

    content = (f"<h1>Incident report · INC-{incident.id:04d}</h1><p>{esc(incident.title)}</p>"
               + section("Incident overview", [incident.description,
                         f"Status: {incident.status} · Severity: {incident.severity} · Category: {incident.category}",
                         f"Opened: {incident.created} · Reported event: {incident.occurred or 'Unspecified'}",
                         f"Device: {asset.id} · {asset.os} · VPN {asset.client} · {asset.profile}" if asset else "Device: Unassigned"]))
    for run in reversed(runs):
        intake = run.get("intake") or {}
        content += section(f"Investigation {run['id']}", [f"Service: {intake.get('service', incident.category)}",
                           f"State: {run['state']}", run.get("summary") or "No analysis summary recorded."])
        hypotheses = run["hypotheses"]
        batch = hypotheses[-1]["payload"].get("batch") if hypotheses else None
        if hypotheses:
            content += section("Ranked root-cause hypotheses", [
                f"{item['rank']}. {item['cause']} ({item['confidence']}) — {item['explanation']} "
                f"Support: {', '.join(item['supporting_evidence']) or 'None'}; "
                f"contradictions: {', '.join(item['contradictory_evidence']) or 'None'}."
                for row in hypotheses if (item := row["payload"]).get("batch") == batch
            ])
        if run["diagnostics"]:
            content += section("Diagnostics", [f"{'Simulated · ' if item.get('simulated') else ''}"
                              f"{item.get('check')}: {item.get('result')}. {item.get('detail', '')} "
                              + ", ".join(item.get("evidence_ids", []))
                              for row in run["diagnostics"] if (item := row["payload"])])
        for row in run["resolutions"]:
            item = row["payload"]
            if item.get("kind") == "recommendation":
                content += section("Recommendation", [item["recommendation"], item["reason"],
                    *(f"Prerequisite: {step}" for step in item["prerequisites"]),
                    *(f"{i}. {step}" for i, step in enumerate(item["steps"], 1)),
                    f"Expected outcome: {item['expected_outcome']}",
                    "Citations: " + ", ".join(item.get("supporting_evidence", []))])
            elif item.get("kind") == "action":
                content += section("Action recorded", [row["created"], item["confirmation"], item["action"]])
            elif item.get("kind") == "verification":
                content += section("Recovery verification", [item["result"], item["detail"],
                                   "Telemetry: " + ", ".join(item.get("evidence_ids", []))])
        content += section("Timeline", [f"{s['created']} · {s['agent']} · {s['label']}" for s in run["stages"]])
    if evidence:
        content += section("Evidence and citations", [
            f"{row.id} · {row.source} · {row.timestamp}: "
            + str(row.content.get("text") or row.content.get("message") or json.dumps(row.content, ensure_ascii=False))[:320]
            for row in evidence])
    for ticket in tickets:
        content += section(f"Local support ticket TKT-{ticket.id:04d}", [ticket.team + " · " + ticket.status,
                           ticket.description, ticket.summary])
    story = pymupdf.Story(html=content, user_css="""
        body { font-family: sans-serif; font-size: 10pt; color: #203247; }
        h1 { font-size: 21pt; color: #173e73; }
        h2 { font-size: 13pt; color: #173e73; margin-top: 14pt; }
        p { margin: 4pt 0 7pt; white-space: pre-wrap; }
    """)
    import io
    buffer = io.BytesIO()
    writer = pymupdf.DocumentWriter(buffer)
    more = True
    page = pymupdf.paper_rect("a4")
    while more:
        device = writer.begin_page(page)
        more, _ = story.place(page + (42, 42, -42, -42))
        story.draw(device)
        writer.end_page()
    writer.close()
    return buffer.getvalue()

