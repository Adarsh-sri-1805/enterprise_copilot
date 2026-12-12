import os
from pathlib import Path

from sqlalchemy.orm import Session

from backend.db import DB_PATH, Setting

ROOT=Path(__file__).resolve().parents[1]
EMBEDDING_MODEL=os.getenv("COPILOT_EMBEDDING_MODEL","sentence-transformers/all-MiniLM-L6-v2")
INDEX_DIR=ROOT / os.getenv("WORKBENCH_INDEX","runtime/vector-index") / DB_PATH.stem


def settings(db: Session):
    default=os.getenv("COPILOT_PROVIDER","offline").lower()
    if default not in ("offline","gemini","groq","openrouter"):
        default="offline"
    row=db.get(Setting,1)
    return {"provider":default,"model":os.getenv(f"{default.upper()}_MODEL",""),
            "chat_model":"","fallback_provider":None,"fallback_model":"","chunk_size":900,"overlap":120,"top_k":5,"theme":"light",**(row.values if row else {})}


def api_key(provider):
    if provider not in ("gemini","groq","openrouter"):
        return ""
    return os.getenv(f"{provider.upper()}_API_KEY","").strip()

