"""Read-only diagnostic tools used in approval-gated CrewAI recovery."""
from datetime import datetime, timedelta

from backend.schemas import DiagnosticResult


def verify_recovery(events, asset_id, applied_at, evidence_ids=()):
    """Evaluate replay telemetry after an operator-recorded remediation timestamp."""
    data=sorted((event for event in events if event.asset_id==asset_id
                 and datetime.fromisoformat(event.timestamp)>=applied_at),key=lambda event:event.timestamp)
    last_up=None
    last_access=None
    failure=False
    for event in data:
        timestamp=datetime.fromisoformat(event.timestamp)
        if event.event in {"TUNNEL_UP","RECOVERY_OK"}:
            last_up=timestamp
            last_access=None
            failure=False
        elif event.connection=="disconnected" or event.level in {"ERROR","CRITICAL"}:
            last_up=None
            last_access=None
            failure=True
        elif event.event=="ACCESS_OK" and last_up:
            last_access=timestamp
    verified=last_up and last_access and datetime.fromisoformat(data[-1].timestamp)-last_up>=timedelta(minutes=5)
    return DiagnosticResult(check="VPN reconnect, internal access and five-minute stability",
                            simulated=True,result="pass" if verified else "fail" if failure else "inconclusive",
                            evidence_ids=list(evidence_ids))

