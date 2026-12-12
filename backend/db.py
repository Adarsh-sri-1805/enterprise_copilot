"""Relational storage: SQLite for local development, TiDB Cloud (MySQL protocol) in production.

Set DATABASE_URL to a MySQL-protocol URL (mysql+pymysql://user:password@host:4000/database) to use TiDB.
Without it the workbench keeps using the local SQLite file named by WORKBENCH_DB.
"""
import logging
import os
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import (JSON, Double, ForeignKey, LargeBinary, String, Text, create_engine, event, inspect, select,
                        text)
from sqlalchemy.dialects import mysql
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker
from sqlalchemy.schema import CreateTable

ROOT=Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")
load_dotenv(ROOT / "backend" / ".env")
logger=logging.getLogger(__name__)

# Free text has no practical length limit in SQLite. MySQL/TiDB TEXT stops at 64 KB, so use LONGTEXT there.
LongText=Text().with_variant(mysql.LONGTEXT(),"mysql","mariadb")
Blob=LargeBinary().with_variant(mysql.LONGBLOB(),"mysql","mariadb")


class DatabaseConfigError(RuntimeError):
    pass


def database_url():
    raw=os.getenv("DATABASE_URL","").strip()
    if not raw:
        path=ROOT / os.getenv("WORKBENCH_DB","runtime/workbench.sqlite3")
        path.parent.mkdir(parents=True,exist_ok=True)
        return make_url(f"sqlite:///{path.as_posix()}")
    url=make_url(raw)
    backend=url.get_backend_name()
    if backend.startswith("postgres"):
        raise DatabaseConfigError("DATABASE_URL must use the MySQL protocol for TiDB Cloud "
                                  "(mysql+pymysql://...). PostgreSQL URLs are not supported.")
    if backend in ("mysql","mariadb","tidb") and url.get_driver_name() in ("mysqldb","","tidb"):
        # TiDB Cloud speaks the MySQL wire protocol; PyMySQL is pure Python and needs no system libraries.
        url=url.set(drivername="mysql+pymysql")
    elif backend!="sqlite" and backend not in ("mysql","mariadb"):
        raise DatabaseConfigError(f"Unsupported DATABASE_URL backend '{backend}'. Use mysql+pymysql:// for TiDB Cloud.")
    return url


def engine_options(url):
    if url.get_backend_name()=="sqlite":
        return {"connect_args":{"timeout":30}}
    connect_args={"charset":"utf8mb4"}
    ssl_mode=os.getenv("DATABASE_SSL","auto").strip().lower()
    local=url.host in (None,"","localhost","127.0.0.1","::1")
    url_has_ssl=any(key.startswith("ssl") for key in url.query)
    if not url_has_ssl and (ssl_mode in ("require","true","1") or (ssl_mode=="auto" and not local)):
        # TiDB Cloud Starter only accepts TLS connections. Verify the server certificate and host name.
        import certifi
        ca=os.getenv("DATABASE_SSL_CA","").strip()
        if ca and not Path(ca).is_file():
            # A CA path copied from a developer machine does not exist on Render; certifi includes ISRG Root X1.
            logging.getLogger(__name__).warning("DATABASE_SSL_CA file not found; using the bundled certifi CA list",
                                                extra={"event":"db.ssl_ca_missing"})
            ca=""
        connect_args["ssl"]={"ca":ca or certifi.where(),"check_hostname":True}
    # READ COMMITTED: after a guarded transaction acquires the workbench lock (SELECT ... FOR UPDATE), its
    # following reads must see rows committed while it waited. Under TiDB's pessimistic REPEATABLE READ the
    # snapshot is taken at the first statement, before the lock wait, which could expose stale run state.
    return {"connect_args":connect_args,"isolation_level":"READ COMMITTED","pool_pre_ping":True,
            "pool_recycle":int(os.getenv("DATABASE_POOL_RECYCLE","280")),
            "pool_size":int(os.getenv("DATABASE_POOL_SIZE","5")),
            "max_overflow":int(os.getenv("DATABASE_MAX_OVERFLOW","5")),
            "pool_timeout":int(os.getenv("DATABASE_POOL_TIMEOUT","30"))}


URL=database_url()
DIALECT=URL.get_backend_name()
# Kept for older imports: the SQLite file path when running locally, otherwise None.
DB_PATH=Path(URL.database) if DIALECT=="sqlite" and URL.database else None
engine=create_engine(URL,**engine_options(URL))
Session=sessionmaker(engine,expire_on_commit=False)


@event.listens_for(engine,"connect")
def configure(connection, record):
    if DIALECT=="sqlite":
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA journal_mode=WAL")
        return
    cursor=connection.cursor()
    try:
        cursor.execute("SET SESSION foreign_key_checks=1")
        cursor.execute("SELECT VERSION()")
        version=str(cursor.fetchone()[0])
        if "TiDB" in version:
            # Row locks taken with SELECT ... FOR UPDATE must block, which requires pessimistic transactions.
            cursor.execute("SET SESSION tidb_txn_mode='pessimistic'")
        record.info["server_version"]=version
    finally:
        cursor.close()


@compiles(CreateTable,"mysql")
def create_table_with_ordered_ids(element, compiler, **kw):
    """Ask TiDB for strictly increasing AUTO_INCREMENT values.

    TiDB normally caches ID ranges per server, so rows inserted later can receive smaller IDs. Messages, stages and
    findings are ordered by ID, so the workbench needs MySQL-compatible ordering. MySQL ignores this TiDB comment.
    """
    ddl=compiler.visit_create_table(element,**kw)
    if element.element.autoincrement_column is not None:
        ddl=ddl.rstrip()+" /*T![auto_id_cache] AUTO_ID_CACHE=1 */\n\n"
    return ddl


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Base(DeclarativeBase):
    # MySQL needs explicit VARCHAR lengths. Long free text columns override this with LongText.
    type_annotation_map={str:String(255),float:Double()}

    def data(self):
        return {column.key:getattr(self,column.key) for column in self.__table__.columns}


class Record(Base):
    __abstract__=True
    id: Mapped[int]=mapped_column(primary_key=True)
    created: Mapped[str]=mapped_column(String(40),default=now)


class Asset(Base):
    __tablename__="assets"
    id: Mapped[str]=mapped_column(primary_key=True)
    owner: Mapped[str]
    os: Mapped[str]
    client: Mapped[str]
    profile: Mapped[str]


class Incident(Record):
    __tablename__="incidents"
    title: Mapped[str]=mapped_column(LongText)
    description: Mapped[str]=mapped_column(LongText)
    category: Mapped[str]=mapped_column(LongText)
    severity: Mapped[str]
    status: Mapped[str]
    asset_id: Mapped[str | None]=mapped_column(ForeignKey("assets.id"))
    occurred: Mapped[str | None]=mapped_column(String(40))
    synthetic: Mapped[bool]=mapped_column(default=False)


class Conversation(Record):
    __tablename__="conversations"
    title: Mapped[str]=mapped_column(LongText)
    incident_id: Mapped[int]=mapped_column(ForeignKey("incidents.id", ondelete="CASCADE"),index=True)


class Message(Record):
    __tablename__="messages"
    conversation_id: Mapped[int]=mapped_column(ForeignKey("conversations.id",ondelete="CASCADE"),index=True)
    role: Mapped[str]
    body: Mapped[str]=mapped_column(LongText)


class Document(Record):
    __tablename__="documents"
    title: Mapped[str]=mapped_column(LongText)
    category: Mapped[str]
    digest: Mapped[str]=mapped_column(String(64),unique=True)
    sections: Mapped[list]=mapped_column(JSON)
    synthetic: Mapped[bool]=mapped_column(default=False)

    def data(self):
        return {k:v for k,v in super().data().items() if k not in ("sections","digest")}


class Chunk(Record):
    __tablename__="document_chunks"
    document_id: Mapped[int]=mapped_column(ForeignKey("documents.id",ondelete="CASCADE"),index=True)
    source: Mapped[str]=mapped_column(LongText)
    text: Mapped[str]=mapped_column(LongText)


class Historical(Record):
    __tablename__="historical_incidents"
    asset_id: Mapped[str]=mapped_column(ForeignKey("assets.id"))
    symptoms: Mapped[str]=mapped_column(LongText)
    error_code: Mapped[str]
    description: Mapped[str]=mapped_column(LongText)
    resolution: Mapped[str]=mapped_column(LongText)


class LogFile(Record):
    __tablename__="log_files"
    name: Mapped[str]=mapped_column(LongText)
    incident_id: Mapped[int | None]=mapped_column(ForeignKey("incidents.id",ondelete="SET NULL"))
    synthetic: Mapped[bool]=mapped_column(default=False)


class LogEvent(Record):
    __tablename__="log_events"
    file_id: Mapped[int]=mapped_column(ForeignKey("log_files.id",ondelete="CASCADE"),index=True)
    timestamp: Mapped[str]=mapped_column(String(40))
    asset_id: Mapped[str]=mapped_column(index=True)
    level: Mapped[str]=mapped_column(LongText)
    event: Mapped[str]=mapped_column(LongText)
    code: Mapped[str]=mapped_column(LongText)
    message: Mapped[str]=mapped_column(LongText)
    connection: Mapped[str]=mapped_column(String(32))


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
    kind: Mapped[str]=mapped_column(String(40))
    source: Mapped[str]=mapped_column(LongText)
    content: Mapped[dict]=mapped_column(JSON)
    timestamp: Mapped[str]=mapped_column(String(40))
    relevance: Mapped[float]


class Ticket(Record):
    __tablename__="tickets"
    title: Mapped[str | None]
    incident_id: Mapped[int]=mapped_column(ForeignKey("incidents.id",ondelete="CASCADE"),index=True)
    severity: Mapped[str]
    description: Mapped[str]=mapped_column(LongText)
    status: Mapped[str]
    team: Mapped[str]=mapped_column(LongText)
    summary: Mapped[str]=mapped_column(LongText)


class Activity(Record):
    __tablename__="activity"
    incident_id: Mapped[int | None]=mapped_column(ForeignKey("incidents.id",ondelete="SET NULL"))
    event: Mapped[str]=mapped_column(LongText)


class Setting(Base):
    __tablename__="settings"
    id: Mapped[int]=mapped_column(primary_key=True)
    values: Mapped[dict]=mapped_column(JSON)


class AppLock(Base):
    """One row per named lock. Locking the row serializes guarded agent transitions across connections."""
    __tablename__="app_locks"
    name: Mapped[str]=mapped_column(String(64),primary_key=True)


class VectorIndexState(Base):
    """Which embedding model built the vector collection, and which knowledge entries it holds."""
    __tablename__="vector_index_state"
    collection: Mapped[str]=mapped_column(String(255),primary_key=True)
    signature: Mapped[str]
    provider: Mapped[str]=mapped_column(String(64))
    model: Mapped[str]
    dimensions: Mapped[int]
    entries: Mapped[int]
    digest: Mapped[str]=mapped_column(String(64))
    updated: Mapped[str]=mapped_column(String(40),default=now)


WORKBENCH_LOCK="workbench"


def serialize(db, name=WORKBENCH_LOCK):
    """Take the workbench write lock for the current transaction (replacement for SQLite BEGIN IMMEDIATE).

    SQLite: BEGIN IMMEDIATE takes the database write lock. MySQL/TiDB: SELECT ... FOR UPDATE on a lock row blocks
    every other guarded transaction until this one commits or rolls back.
    """
    if db.get_bind().dialect.name=="sqlite":
        db.execute(text("BEGIN IMMEDIATE"))
    else:
        db.execute(select(AppLock.name).where(AppLock.name==name).with_for_update())


def load_models():
    """Import every module that declares tables so create_all sees the complete schema."""
    import backend.agent_db  # noqa: F401
    import backend.evidence  # noqa: F401


def init_db():
    """Create missing tables and the lock row. Never drops, truncates or alters existing tables."""
    load_models()
    existing=set(inspect(engine).get_table_names())
    Base.metadata.create_all(engine)
    created=sorted(set(Base.metadata.tables)-existing)
    try:
        with Session.begin() as db:
            if db.get(AppLock,WORKBENCH_LOCK) is None:
                db.add(AppLock(name=WORKBENCH_LOCK))
    except IntegrityError:
        pass  # Another process inserted the lock row first.
    if created:
        logger.info("Created database tables: %s",", ".join(created),extra={"event":"db.schema_created"})
    return created


def check_database():
    """Return connection details for health checks without exposing credentials."""
    with engine.connect() as connection:
        version=connection.execute(text("SELECT sqlite_version()" if DIALECT=="sqlite" else "SELECT VERSION()")).scalar()
    return {"dialect":DIALECT,"driver":URL.get_driver_name() or "pysqlite","server_version":str(version),
            "host":URL.host or "local file","database":Path(URL.database).name if DIALECT=="sqlite" else URL.database}
