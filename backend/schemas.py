from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints, AwareDatetime, field_validator, model_validator

Text=Annotated[str,StringConstraints(strip_whitespace=True,min_length=1,max_length=4000)]
Status=Literal["Open","Investigating","Awaiting Confirmation","Resolved","Escalated"]
Severity=Literal["Low","Medium","High","Critical"]


class IncidentInput(BaseModel):
    title: Text
    description: Text
    category: Text="VPN"
    severity: Severity="Medium"
    status: Status="Open"
    asset_id: str | None=None
    occurred: AwareDatetime | None=None


class ConversationInput(BaseModel):
    title: Text
    incident_id: int


class MessageInput(BaseModel):
    body: Text


class TicketInput(BaseModel):
    incident_id: int
    severity: Severity="Medium"
    description: Text
    status: Literal["Open","Assigned","Waiting","Closed"]="Open"
    team: Text="Network Operations"
    summary: str=""


class AppSettings(BaseModel):
    provider: Literal["offline","gemini","groq"]="offline"
    model: str=Field("",pattern=r"^[A-Za-z0-9_.:/-]{0,150}$")
    chunk_size: int=Field(900,ge=200,le=1400)
    overlap: int=Field(120,ge=0,le=400)
    top_k: int=Field(5,ge=1,le=20)
    theme: Literal["light","dark"]="light"
    api_key: str | None=Field(None, max_length=500, exclude=True)

    @model_validator(mode="after")
    def check_overlap(self):
        if self.overlap>=self.chunk_size:
            raise ValueError("Overlap must be smaller than chunk size.")
        return self


class LogInput(BaseModel):
    timestamp: AwareDatetime
    asset_id: Text
    event: Text
    level: Text
    code: str=""
    message: Text
    connection: Literal["connected","disconnected","unknown"]="unknown"
    source: str | None=None

    @field_validator("level")
    @classmethod
    def normalize_level(cls,value):
        return value.upper()


class IncidentClassification(BaseModel):
    category: str
    severity: Severity
    rationale: str
    evidence_ids: list[str]


class RootCauseHypothesis(BaseModel):
    cause: str
    rationale: str
    confidence: float=Field(ge=0,le=1)
    evidence_ids: list[str]


class DiagnosticResult(BaseModel):
    check: str
    simulated: bool
    result: Literal["pass","fail","inconclusive"]
    evidence_ids: list[str]


class ResolutionRecommendation(BaseModel):
    action: str
    verification: list[str]
    evidence_ids: list[str]
    requires_approval: bool=True

