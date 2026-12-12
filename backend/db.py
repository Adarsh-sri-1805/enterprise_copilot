import os
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import JSON, ForeignKey, String, create_engine, event
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker

ROOT=Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")
load_dotenv(ROOT / "backend" / ".env")
DB_PATH=ROOT / os.getenv("WORKBENCH_DB","runtime/workbench.sqlite3")
DB_PATH.parent.mkdir(parents=True,exist_ok=True)
engine=create_engine(f"sqlite:///{DB_PATH.as_posix()}", connect_args={"timeout": 30})
Session=sessionmaker(engine,expire_on_commit=False)


@event.listens_for(engine,"connect")
def configure(connection, record):
    connection.execute("PRAGMA foreign_keys=ON")
    connection.execute("PRAGMA journal_mode=WAL")


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Base(DeclarativeBase):
    def data(self):
        return {column.key:getattr(self,column.key) for column in self.__table__.columns}


class Record(Base):
    __abstract__=True
    id: Mapped[int]=mapped_column(primary_key=True)
    created: Mapped[str]=mapped_column(default=now)


class Asset(Base):
    __tablename__="assets"
    id: Mapped[str]=mapped_column(primary_key=True)
    owner: Mapped[str]
    os: Mapped[str]
    client: Mapped[str]
    profile: Mapped[str]


class Incident(Record):
    __tablename__="incidents"
    title: Mapped[str]
    description: Mapped[str]
    category: Mapped[str]
    severity: Mapped[str]
    status: Mapped[str]
    asset_id: Mapped[str | None]=mapped_column(ForeignKey("assets.id"))
    occurred: Mapped[str | None]
    synthetic: Mapped[bool]=mapped_column(default=False)


class Conversation(Record):
    __tablename__="conversations"
    title: Mapped[str]
    incident_id: Mapped[int]=mapped_column(ForeignKey("incidents.id", ondelete="CASCADE"),index=True)


class Message(Record):
    __tablename__="messages"
    conversation_id: Mapped[int]=mapped_column(ForeignKey("conversations.id",ondelete="CASCADE"),index=True)
    role: Mapped[str]
    body: Mapped[str]


class Document(Record):
    __tablename__="documents"
    title: Mapped[str]
    category: Mapped[str]
    digest: Mapped[str]=mapped_column(unique=True)
    sections: Mapped[list]=mapped_column(JSON)
    synthetic: Mapped[bool]=mapped_column(default=False)

    def data(self):
        return {k:v for k,v in super().data().items() if k not in ("sections","digest")}


class Chunk(Record):
    __tablename__="document_chunks"
    document_id: Mapped[int]=mapped_column(ForeignKey("documents.id",ondelete="CASCADE"),index=True)
    source: Mapped[str]
    text: Mapped[str]


class Historical(Record):
    __tablename__="historical_incidents"
    asset_id: Mapped[str]=mapped_column(ForeignKey("assets.id"))
    symptoms: Mapped[str]
    error_code: Mapped[str]
    description: Mapped[str]
    resolution: Mapped[str]


class LogFile(Record):
    __tablename__="log_files"
    name: Mapped[str]
    incident_id: Mapped[int | None]=mapped_column(ForeignKey("incidents.id",ondelete="SET NULL"))
    synthetic: Mapped[bool]=mapped_column(default=False)


class LogEvent(Record):
    __tablename__="log_events"
    file_id: Mapped[int]=mapped_column(ForeignKey("log_files.id",ondelete="CASCADE"),index=True)
    timestamp: Mapped[str]
    asset_id: Mapped[str]=mapped_column(index=True)
    level: Mapped[str]
    event: Mapped[str]
    code: Mapped[str]
    message: Mapped[str]
    connection: Mapped[str]


class Investigation(Record):
    __tablename__="investigations"
    incident_id: Mapped[int]=mapped_column(ForeignKey("incidents.id",ondelete="CASCADE"),index=True)
    state: Mapped[str]=mapped_column(default="Evidence collected")


class InvestigationRecord(Record):
    __abstract__=True
    investigation_id: Mapped[int]=mapped_column(ForeignKey("investigations.id",ondelete="CASCADE"),index=True)
    payload: Mapped[dict]=mapped_column(JSON)


class Hypothesis(InvestigationRecord):
    __tablename__="hypotheses"


class Diagnostic(InvestigationRecord):
    __tablename__="diagnostics"


class Resolution(InvestigationRecord):
    __tablename__="resolutions"


class Evidence(Base):
    __tablename__="evidence"
    id: Mapped[str]=mapped_column(String(24),primary_key=True)
    incident_id: Mapped[int]=mapped_column(ForeignKey("incidents.id",ondelete="CASCADE"),index=True)
    kind: Mapped[str]
    source: Mapped[str]
    content: Mapped[dict]=mapped_column(JSON)
    timestamp: Mapped[str]
    relevance: Mapped[float]


class Ticket(Record):
    __tablename__="tickets"
    title: Mapped[str | None]
    incident_id: Mapped[int]=mapped_column(ForeignKey("incidents.id",ondelete="CASCADE"),index=True)
    severity: Mapped[str]
    description: Mapped[str]
    status: Mapped[str]
    team: Mapped[str]
    summary: Mapped[str]


class Activity(Record):
    __tablename__="activity"
    incident_id: Mapped[int | None]=mapped_column(ForeignKey("incidents.id",ondelete="SET NULL"))
    event: Mapped[str]


class Setting(Base):
    __tablename__="settings"
    id: Mapped[int]=mapped_column(primary_key=True)
    values: Mapped[dict]=mapped_column(JSON)

