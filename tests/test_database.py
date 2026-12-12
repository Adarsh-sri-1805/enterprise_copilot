"""Relational layer: connection, CRUD, relationships, MySQL/TiDB DDL compatibility and URL handling."""
import pytest
from sqlalchemy import Integer, String, Text, select
from sqlalchemy.dialects import mysql
from sqlalchemy.schema import CreateTable


def test_connection(client):
    from backend.db import check_database
    from backend.db import DIALECT
    info=check_database()
    assert info["dialect"]==DIALECT and info["server_version"]


def test_crud_and_cascading_relationships(client):
    from backend.agent_db import AgentRun
    from backend.db import Conversation, Incident, Investigation, Message, Session
    with Session.begin() as db:
        incident=Incident(title="DB test",description="cascade",category="VPN",severity="Low",status="Open")
        db.add(incident)
        db.flush()
        conversation=Conversation(title="DB test",incident_id=incident.id)
        db.add(conversation)
        db.flush()
        db.add(Message(conversation_id=conversation.id,role="operator",body="hello"))
        investigation=Investigation(incident_id=incident.id,state="ready")
        db.add(investigation)
        db.flush()
        db.add(AgentRun(id=investigation.id,conversation_id=conversation.id,data_state={"k":[1,2]}))
        ids=(incident.id,conversation.id,investigation.id)
    with Session() as db:
        assert db.get(AgentRun,ids[2]).data_state=={"k":[1,2]}
        assert db.scalar(select(Message.body).where(Message.conversation_id==ids[1]))=="hello"
    with Session.begin() as db:
        db.get(Incident,ids[0]).title="DB test updated"
    with Session.begin() as db:
        db.delete(db.get(Incident,ids[0]))
    with Session() as db:
        assert db.get(Conversation,ids[1]) is None
        assert db.get(Investigation,ids[2]) is None
        assert db.get(AgentRun,ids[2]) is None
        assert db.scalar(select(Message).where(Message.conversation_id==ids[1])) is None


def test_init_db_is_idempotent_and_non_destructive(client):
    from backend.db import Incident, Session, init_db
    with Session.begin() as db:
        before=db.scalar(select(Incident.id).order_by(Incident.id).limit(1))
    assert init_db()==[]
    with Session() as db:
        assert db.get(Incident,before) is not None


def all_tables():
    from backend.db import Base, load_models
    load_models()
    return Base.metadata.sorted_tables


@pytest.mark.parametrize("table",all_tables(),ids=lambda table:table.name)
def test_mysql_ddl_is_valid_for_tidb(table):
    """Every table must compile for MySQL: sized VARCHARs, no TEXT/BLOB in keys, monotonic IDs on TiDB."""
    ddl=str(CreateTable(table).compile(dialect=mysql.dialect()))
    assert "VARCHAR," not in ddl and "VARCHAR NOT" not in ddl and "VARCHAR)" not in ddl
    indexed={column.name for index in table.indexes for column in index.columns}
    keyed=indexed|{c.name for c in table.primary_key.columns}|{fk.parent.name for fk in table.foreign_keys}
    keyed|={c.name for constraint in table.constraints if constraint.__class__.__name__=="UniqueConstraint"
            for c in constraint.columns}
    for name in keyed:
        column=table.columns[name]
        assert isinstance(column.type,(Integer,String)) and not isinstance(column.type,Text), name
        if isinstance(column.type,String):
            assert column.type.length and column.type.length<=768, name
    if table.autoincrement_column is not None:
        assert "/*T![auto_id_cache] AUTO_ID_CACHE=1 */" in ddl
    else:
        assert "AUTO_ID_CACHE" not in ddl


def test_free_text_columns_use_longtext_on_mysql():
    from backend.db import Incident, Message
    ddl=str(CreateTable(Message.__table__).compile(dialect=mysql.dialect()))
    assert "body LONGTEXT" in ddl
    assert "description LONGTEXT" in str(CreateTable(Incident.__table__).compile(dialect=mysql.dialect()))


def test_lock_uses_select_for_update_on_mysql():
    from backend.db import AppLock
    statement=select(AppLock.name).where(AppLock.name=="workbench").with_for_update()
    assert "FOR UPDATE" in str(statement.compile(dialect=mysql.dialect()))


def test_serialize_blocks_concurrent_guarded_transactions(client):
    """Two guarded transactions never overlap (SQLite BEGIN IMMEDIATE, MySQL/TiDB SELECT ... FOR UPDATE)."""
    import threading
    import time
    from backend.db import Session, serialize
    events=[]
    entered=threading.Event()

    def first():
        with Session.begin() as db:
            serialize(db)
            events.append("first-locked")
            entered.set()
            time.sleep(0.5)
            events.append("first-done")

    def second():
        entered.wait(5)
        with Session.begin() as db:
            serialize(db)
            events.append("second-locked")
    threads=[threading.Thread(target=first),threading.Thread(target=second)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)
    assert events==["first-locked","first-done","second-locked"]


def test_database_url_normalization(monkeypatch):
    from backend import db
    monkeypatch.setenv("DATABASE_URL","mysql://user:secret@gateway01.example.tidbcloud.com:4000/copilot")
    url=db.database_url()
    assert url.drivername=="mysql+pymysql" and url.port==4000 and url.database=="copilot"
    options=db.engine_options(url)
    assert options["pool_pre_ping"] and options["connect_args"]["charset"]=="utf8mb4"
    assert options["connect_args"]["ssl"]["check_hostname"] is True and options["connect_args"]["ssl"]["ca"]
    monkeypatch.setenv("DATABASE_URL","mysql+pymysql://root@127.0.0.1:3306/copilot")
    assert "ssl" not in db.engine_options(db.database_url())["connect_args"]
    monkeypatch.setenv("DATABASE_URL","postgresql://user:pw@host/db")
    with pytest.raises(db.DatabaseConfigError):
        db.database_url()
    monkeypatch.setenv("DATABASE_URL","")
    assert db.database_url().get_backend_name()=="sqlite"


def test_reads_after_lock_see_changes_committed_while_waiting(client):
    """Guards against stale reads after waiting for the workbench lock (READ COMMITTED on MySQL/TiDB)."""
    import threading
    import time
    from backend.db import Session, Setting, serialize
    with Session.begin() as db:
        row=db.get(Setting,99) or Setting(id=99,values={"n":0})
        row.values={"n":0}
        db.merge(row)
    locked=threading.Event()
    seen={}

    def writer():
        with Session.begin() as db:
            serialize(db)
            locked.set()
            time.sleep(0.4)
            db.get(Setting,99).values={"n":1}

    def waiter():
        locked.wait(5)
        with Session() as db:
            seen["before"]=db.execute(select(Setting.values).where(Setting.id==99)).scalar()
            db.rollback()  # SQLite: BEGIN IMMEDIATE must start a fresh transaction.
            serialize(db)
            seen["after"]=db.execute(select(Setting.values).where(Setting.id==99)).scalar()
            db.commit()
    threads=[threading.Thread(target=writer),threading.Thread(target=waiter)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)
    assert seen["before"]=={"n":0} and seen["after"]=={"n":1}


def test_missing_ssl_ca_file_falls_back_to_certifi(monkeypatch):
    import certifi
    from sqlalchemy.engine import make_url

    from backend.db import engine_options
    monkeypatch.setenv("DATABASE_SSL","auto")
    monkeypatch.setenv("DATABASE_SSL_CA","C:/does/not/exist/ca.pem")
    options=engine_options(make_url("mysql+pymysql://u:p@gateway01.example.tidbcloud.com:4000/db"))
    assert options["connect_args"]["ssl"]=={"ca":certifi.where(),"check_hostname":True}
