import os

from sqlalchemy.orm import Session

from backend.db import ROOT, Setting  # noqa: F401  (ROOT is re-exported for older imports)

PROVIDERS=("offline","gemini","groq")


def settings(db: Session):
    default=os.getenv("COPILOT_PROVIDER","offline").lower()
<<<<<<< HEAD
    if default not in ("offline","gemini","groq","openrouter"):
        default="offline"
    row=db.get(Setting,1)
    return {"provider":default,"model":os.getenv(f"{default.upper()}_MODEL",""),
            "chat_model":"","fallback_provider":None,"fallback_model":"","chunk_size":900,"overlap":120,"top_k":5,"theme":"light",**(row.values if row else {})}
=======
    if default not in PROVIDERS:
        default="offline"
    row=db.get(Setting,1)
    values={"provider":default,"model":os.getenv(f"{default.upper()}_MODEL",""),
            "chunk_size":900,"overlap":120,"top_k":5,"theme":"light",**(row.values if row else {})}
    if not values.get("model") and values["provider"] in ("gemini","groq"):
        # A model left blank on the Settings page falls back to GEMINI_MODEL / GROQ_MODEL from the environment.
        values["model"]=os.getenv(f"{values['provider'].upper()}_MODEL","")
    return values
>>>>>>> 8abbb4f (Migrate infrastructure and prepare cloud deployment)


def api_key(provider):
    if provider not in ("gemini","groq","openrouter"):
        return ""
    return os.getenv(f"{provider.upper()}_API_KEY","").strip()
