from typing import Literal

from pydantic import BaseModel, Field


class Intake(BaseModel):
    title: str = Field(min_length=1, max_length=140)
    category: str = Field(min_length=1, max_length=80)
    service: str = Field(min_length=1, max_length=100)
    severity: Literal["Low", "Medium", "High", "Critical"]
    symptoms: list[str]
    device_details: list[str]
    error_messages: list[str]
    missing_information: list[str]
    question: str = ""


class RetrievalSummary(BaseModel):
    summary: str
    evidence_ids: list[str]
    gaps: list[str]


class HypothesisOutput(BaseModel):
    cause: str
    confidence: Literal["High", "Medium", "Low"]
    supporting_evidence: list[str]
    contradictory_evidence: list[str]
    explanation: str
    checks: list[str]


class InvestigationOutput(BaseModel):
    summary: str
    hypotheses: list[HypothesisOutput] = Field(max_length=4)
    missing_evidence: list[str]


class DiagnosticPlan(BaseModel):
    checks: list[Literal["client", "network", "dns", "authentication", "configuration",
                         "session", "gateway", "connection", "firewall"]] = Field(max_length=4)


class ResolutionOutput(BaseModel):
    recommendation: str
    reason: str
    prerequisites: list[str]
    steps: list[str]
    supporting_evidence: list[str]
    expected_outcome: str
    requires_confirmation: bool = True
    simulation_actions: list[Literal["upgrade_client", "stabilize_network", "restore_dns", "fresh_mfa",
                                     "renew_credentials", "refresh_profile", "reconnect",
                                     "restore_gateway"]] = Field(default_factory=list, max_length=4)
    disposition: Literal["recommend", "request_logs", "escalate"]
    next_steps: list[str]


class FollowUp(BaseModel):
    answer: str
    evidence_ids: list[str]

