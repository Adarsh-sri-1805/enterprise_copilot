"""Clearly labeled general IT examples for the bundled knowledge base."""
from backend.db import Setting
from backend.retrieval import add_document

SAMPLES = {
    "Wi-Fi and internet": "Check whether other sites or devices are affected. Reconnect to the known Wi-Fi network. "
    "Compare Ethernet or a known-good network if available. Record the error, time, and device before escalating a broader outage.",
    "DNS basics": "Test whether one hostname or multiple services fail. Compare with a known working network. "
    "Record the exact hostname and error. Keep managed DNS settings in place and refer persistent failures to support.",
    "Password and account access": "Use the organization's published self-service reset and MFA recovery options. "
    "Check account selection and keyboard layout. Keep passwords, verification codes, and recovery keys private.",
    "Operating system and device checks": "Save work before restarting. Check free disk space and pending updates. "
    "Observe when the error began, capture its exact text, and check whether another device sees the same issue.",
    "Software installation": "Use the organization's approved software catalog when available. Check operating system "
    "compatibility and available storage. Record installer errors and ask support about licensing or admin approval.",
}


def seed_support_samples(db, reset=False):
    if not reset and db.get(Setting,3):
        return
    for title,text in SAMPLES.items():
        try:
            add_document(db,f"Sample guide: {title}","General IT",
                         [{"source":"Sample general guidance","text":text}],True)
        except ValueError as exc:
            if "already" not in str(exc).lower():
                raise
    db.merge(Setting(id=3,values={"sample_support_guides":True}))

