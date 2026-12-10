"""Deterministic synthetic evidence for the local demo."""



DOCUMENTS = (
    ("KB-01", "Supported VPN clients", "CLIENT_UNSUPPORTED. The approved baseline is 5.4.2. Upgrade through Company Portal, then reconnect and confirm internal access."),
    ("KB-02", "Unstable links and VPN drops", "LINK_LOSS. Capture the link-loss timestamps. Compare on a stable wired or alternate network and verify the tunnel stays up."),
    ("KB-03", "Sign-in and MFA troubleshooting", "MFA_EXPIRED. Start a fresh sign-in and complete the MFA prompt. Never collect passwords or recovery codes. Confirm a successful sign-in."),
    ("KB-04", "Internal DNS over VPN", "DNS_TIMEOUT. With the tunnel up, check whether the assigned corporate resolver answers internal names. Reapply the managed DNS profile and retry an internal hostname."),
    ("KB-05", "Idle session policy", "IDLE_LIMIT. The remote access policy ends idle tunnels after 30 minutes. Reconnect and confirm access. Keep the approved timeout in place."),
    ("KB-06", "Managed VPN profiles", "PROFILE_MISMATCH. Refresh the managed corporate-v3 profile in Company Portal. Reconnect and check the selected gateway and internal access."),
    ("KB-07", "Recovery verification policy", "After remediation, reconnect, check an internal application, and observe a five-minute stable session. Capture evidence before closing a ticket."),
    ("KB-08", "Escalation and evidence handling policy", "PEER_CLOSED is nonspecific. Correlate client and gateway telemetry by UTC timestamp and asset. Escalate conflicting, missing, or recurrent evidence to Network Operations."),
)

CASES = (
    ("Upgrade blocked", "The VPN drops just after connecting on a device recently restored from an image.", "CLIENT_UNSUPPORTED"),
    ("Drops from home office", "The tunnel disconnects during calls on home Wi-Fi.", "LINK_LOSS"),
    ("Repeated sign-in prompt", "The user sees a fresh VPN prompt after stepping away during login.", "MFA_EXPIRED"),
    ("Connected but apps fail", "The VPN indicator is green, but internal sites cannot be opened by hostname.", "DNS_TIMEOUT"),
    ("Drop after lunch", "The tunnel drops when the laptop is left at the desk during lunch.", "IDLE_LIMIT"),
    ("New laptop cannot connect", "The VPN fails after setup using a saved profile.", "PROFILE_MISMATCH"),
    ("Overnight VPN drop", "The user noticed a disconnected tunnel in the morning after leaving the VPN idle.", "IDLE_LIMIT"),
    ("Cannot resolve intranet", "An internal name fails while the rest of the connection appears healthy.", "DNS_TIMEOUT"),
    ("Intermittent branch disconnects", "The user reports tunnel resets after switching access points.", "LINK_LOSS"),
    ("Unexplained disconnect", "A single abrupt disconnect was reported. The gateway correlation is unavailable.", "PEER_CLOSED"),
)

EVENTS = {
    "CLIENT_UNSUPPORTED": "Gateway rejected installed client 5.2.0; minimum 5.4.2",
    "LINK_LOSS": "Network interface lost carrier; tunnel heartbeat missed",
    "MFA_EXPIRED": "Interactive MFA did not complete before the challenge expired",
    "DNS_TIMEOUT": "Corporate resolver did not answer intranet.example.test",
    "IDLE_LIMIT": "Gateway ended session after 1800 seconds without user traffic",
    "PROFILE_MISMATCH": "Gateway expected corporate-v3 but received corporate-v2",
    "PEER_CLOSED": "Tunnel closed by peer; reason field absent",
}
def asset_id(index):
    return f"SYN-{index + 1:03d}"