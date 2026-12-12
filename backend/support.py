import re
import time

from backend.crew_tasks import SUPPORT, reason
from backend.agent_schemas import FollowUp
from backend.provider import configured_targets, crewai_llm, metric
from backend.retrieval import relevant_passages

GREETING = re.compile(r"^(hello|hi|hey|good (morning|afternoon|evening))[!. ]*$", re.I)


def intent(message):
    text = message.lower().strip()
    if GREETING.fullmatch(text):
        return "greeting"
    if "ticket" in text and re.search(r"\b(status|track|progress|where|update on)\b", text):
        return "status"
    if re.search(r"\b(create|raise|open|file|submit)\b.*\bticket\b", text):
        return "ticket"
    if not re.match(r"^(how (do|can|should|to)|what is|where can|why did)", text) and re.search(
        r"\b(disconnect\w*|keeps failing|keeps dropping|not working|cannot|can't|won't|outage|unable|investigate)\b", text
    ):
        return "investigate"
    return "question"


def passages(db, query):
    started = time.monotonic()
    try:
        results = relevant_passages(db, query[:800], vpn=bool(re.search(r"\b(?:vpn|anyconnect|ipsec)\b",query,re.I)))
    except (RuntimeError, OSError, ValueError, ImportError):
        return []
    finally:
        metric("retrieval", started)
    return [dict(id=row["citation"], text=row["text"][:650], title=row["title"], synthetic=row.get("synthetic", False)) for row in results if row["score"] >= 0.22]


def answer(cfg, query, context, sources, deadline, cancelled=None):
    targets = configured_targets(cfg, fast=True)
    llm = crewai_llm(cfg["provider"], cfg["model"], targets=targets, deadline=deadline, cancelled=cancelled)
    result = reason(llm, SUPPORT, "Answer the latest IT question with practical Markdown. "
                    "If you cannot find an internal policy, label your answer general guidance.",
                    FollowUp, {"question":query,"conversation":context,"sources":sources})
    valid = {row["id"]: row for row in sources}
    return result["answer"], [valid[key] for key in dict.fromkeys(result["evidence_ids"]) if key in valid]

