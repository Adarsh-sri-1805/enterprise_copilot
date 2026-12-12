from datetime import datetime, timezone

from sqlalchemy import select

from backend.db import Asset, LogEvent, LogFile


def held_recovery_file():
    return LogFile.synthetic.is_(True) & LogFile.name.like("Synthetic % · after resolution")


def recovery_events(db, incident, applied_at, simulated):
    query = select(LogEvent).join(LogFile).where(LogEvent.asset_id == incident.asset_id)
    if simulated:
        if not incident.synthetic or not incident.asset_id:
            return []
        query = query.where(LogFile.synthetic.is_(True),
                            LogFile.name == f"Synthetic {incident.asset_id} · after resolution")
    else:
        query = query.where(LogFile.incident_id == incident.id, LogFile.synthetic.is_(False),
                            LogEvent.timestamp >= applied_at.astimezone(timezone.utc).isoformat())
    return list(db.scalars(query.order_by(LogEvent.timestamp, LogEvent.id).limit(300)))


def run_check(db, incident, check, evidence):
    asset = db.get(Asset, incident.asset_id) if incident.asset_id else None
    logs = [row for row in evidence if row.kind == "log"]
    simulated = bool(incident.synthetic)
    codes = {
        "client": {"CLIENT_UNSUPPORTED"}, "network": {"LINK_LOSS", "HEARTBEAT_MISSED"},
        "dns": {"DNS_TIMEOUT", "DNS_FAILURE"}, "authentication": {"AUTH_FAILED", "MFA_EXPIRED", "CREDENTIAL_EXPIRED"},
        "configuration": {"PROFILE_MISMATCH"}, "session": {"SESSION_TIMEOUT", "IDLE_LIMIT"},
        "gateway": {"GATEWAY_UNREACHABLE"}, "firewall": {"FIREWALL_BLOCKED","FIREWALL_DENIED","ACL_DENIED"}, "connection": {"TUNNEL_DOWN", "PEER_CLOSED", "LINK_LOSS"},
    }[check]
    failures = [row for row in logs if row.content.get("event") in codes or row.content.get("code") in codes]
    matching_asset = next((row for row in evidence if row.kind == "asset"), None)
    if failures:
        return {"check": check, "result": "fail", "simulated": simulated,
                "detail": f"Observed {', '.join(sorted({row.content.get('code') or row.content.get('event') for row in failures}))}.",
                "evidence_ids": [row.id for row in failures][:12]}
    if simulated and asset and matching_asset and check in ("client", "configuration"):
        value = asset.client if check == "client" else asset.profile
        baseline = "5.4.2" if check == "client" else "corporate-v3"
        if check == "client":
            try:
                passed = tuple(map(int, value.split("."))) >= (5, 4, 2)
            except ValueError:
                passed = None
        else:
            passed = value == baseline
        result = "inconclusive" if passed is None else "pass" if passed else "fail"
        return {"check": check, "result": result, "simulated": simulated,
                "detail": f"Inventory records {value}; enterprise baseline is {baseline}.",
                "evidence_ids": [matching_asset.id]}
    healthy = ("ACCESS_OK",) if check == "dns" else ("TUNNEL_UP", "RECOVERY_OK")
    relevant = [row for row in logs if row.content.get("event") in healthy]
    if relevant and check in ("dns", "connection", "gateway", "authentication"):
        return {"check": check, "result": "pass", "simulated": simulated,
                "detail": f"{len(relevant)} matching successful events in the sampled period.",
                "evidence_ids": [row.id for row in relevant][:12]}
    return {"check": check, "result": "inconclusive", "simulated": simulated,
            "detail": "The stored records do not establish a result for this check. No live infrastructure was queried.", "evidence_ids": []}


# Bind replay to observed fault signatures and predefined simulated remediation effects.
REPLAY_ACTIONS = {
    "CLIENT_UNSUPPORTED": "upgrade_client",
    "LINK_LOSS": "stabilize_network",
    "DNS_TIMEOUT": "restore_dns",
    "MFA_EXPIRED": "fresh_mfa",
    "CREDENTIAL_EXPIRED": "renew_credentials",
    "PROFILE_MISMATCH": "refresh_profile",
    "IDLE_LIMIT": "reconnect",
    "PEER_CLOSED": "reconnect",
    "GATEWAY_UNREACHABLE": "restore_gateway",
}


def replay_applicable(db, incident, actions):
    codes = set(db.scalars(select(LogEvent.code).join(LogFile).where(
        LogFile.synthetic.is_(True), LogFile.name == f"Synthetic {incident.asset_id} · before resolution",
        LogEvent.asset_id == incident.asset_id,
    )))
    required = {REPLAY_ACTIONS[code] for code in codes if code in REPLAY_ACTIONS}
    return bool(required) and required.issubset(actions)