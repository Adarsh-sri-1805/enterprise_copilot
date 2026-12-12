"""Agent runtime tables added alongside the original investigation records."""
from sqlalchemy import JSON, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from backend.db import Base, LongText, Record, now


class AgentRun(Base):
    __tablename__ = "agent_runs"
    id: Mapped[int] = mapped_column(ForeignKey("investigations.id", ondelete="CASCADE"), primary_key=True)
    conversation_id: Mapped[int] = mapped_column(ForeignKey("conversations.id", ondelete="CASCADE"), unique=True)
    busy: Mapped[bool] = mapped_column(default=False)
    cancel: Mapped[bool] = mapped_column(default=False)
    data_state: Mapped[dict] = mapped_column(JSON, default=dict)


class Stage(Record):
    __tablename__ = "agent_stages"
    investigation_id: Mapped[int] = mapped_column(ForeignKey("investigations.id", ondelete="CASCADE"), index=True)
    agent: Mapped[str]
    label: Mapped[str] = mapped_column(LongText)
    detail: Mapped[str] = mapped_column(LongText)


class Escalation(Base):
    __tablename__ = "agent_escalations"
    id: Mapped[int] = mapped_column(ForeignKey("incidents.id", ondelete="CASCADE"), primary_key=True)
    ticket_id: Mapped[int] = mapped_column(ForeignKey("tickets.id", ondelete="CASCADE"))


class RunLease(Base):
    """Ownership of queued or running work.

    The token ties a worker thread to one queued operation, so a superseded or interrupted worker cannot keep
    writing. The heartbeat lets a restarted process tell live work in another process from abandoned work.
    """
    __tablename__ = "agent_run_leases"
    investigation_id: Mapped[int] = mapped_column(ForeignKey("agent_runs.id", ondelete="CASCADE"), primary_key=True)
    token: Mapped[str] = mapped_column(String(32))
    owner: Mapped[str] = mapped_column(String(64))
    mode: Mapped[str] = mapped_column(String(32))
    heartbeat: Mapped[str] = mapped_column(String(40), default=now)


class AgentExecution(Record):
    """Durable execution history: one row per queued agent operation."""
    __tablename__ = "agent_executions"
    investigation_id: Mapped[int] = mapped_column(ForeignKey("investigations.id", ondelete="CASCADE"), index=True)
    mode: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(32), default="queued")
    provider: Mapped[str] = mapped_column(String(64), default="")
    model: Mapped[str] = mapped_column(default="")
    owner: Mapped[str] = mapped_column(String(64), default="")
    token: Mapped[str] = mapped_column(String(32), index=True)
    started: Mapped[str | None] = mapped_column(String(40))
    finished: Mapped[str | None] = mapped_column(String(40))
    duration_ms: Mapped[int | None]
    error_type: Mapped[str | None] = mapped_column(String(120))
    error: Mapped[str | None] = mapped_column(LongText)
