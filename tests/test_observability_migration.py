"""Structured logging and redaction, and the non-destructive SQLite -> MySQL/TiDB row copy."""
import json
import logging

import pytest
from sqlalchemy import create_engine, func, select

from backend import observability


def test_redaction_of_secrets(monkeypatch):
    monkeypatch.setenv("SOME_SERVICE_TOKEN","tok-1234567890abcdef")
    text=("key=AIzaSyA1234567890abcdefghijklmnopqrstu Bearer abc.def.ghijklmnop "
          "mysql+pymysql://user.root:SuperSecret99@gateway.example:4000/db password=hunter22 tok-1234567890abcdef "
          "gsk_abcdefghijklmnopqrstuvwx")
    redacted=observability.redact(text)
    for secret in ("AIzaSyA1234567890","abc.def.ghijklmnop","SuperSecret99","hunter22","tok-1234567890abcdef","gsk_abcdefgh"):
        assert secret not in redacted
    assert "gateway.example" in redacted


def test_json_log_lines_include_context_and_hide_secrets():
    record=logging.LogRecord("backend.test",logging.WARNING,__file__,1,"Calling with api_key=%s","AIza"+"x"*35,None)
    record.event="agent.stage"
    record.agent="Diagnostic Agent"
    record.duration_ms=12.5
    with observability.log_context(investigation_id=7,incident_id=3):
        line=json.loads(observability.JsonFormatter().format(record))
    assert line["level"]=="WARNING" and line["event"]=="agent.stage" and line["agent"]=="Diagnostic Agent"
    assert line["investigation_id"]==7 and line["incident_id"]==3 and line["duration_ms"]==12.5
    assert "AIza" not in line["message"] and line["timestamp"].endswith("+00:00")


def test_request_log_omits_query_strings(client,caplog):
    with caplog.at_level(logging.INFO,logger="backend.http"):
        client.get("/api/incidents?q=secret-search-term&access_token=v1.123.sig")
    records=[r for r in caplog.records if getattr(r,"event","")=="http.request"]
    assert records and records[-1].path=="/api/incidents" and records[-1].status==200
    assert all("access_token" not in r.getMessage() and "secret-search-term" not in r.getMessage() for r in records)


def test_sentry_is_optional(monkeypatch):
    monkeypatch.setenv("SENTRY_DSN","")
    assert observability.init_sentry() is False
    event={"request":{"headers":{"Authorization":"Bearer abc.def.ghijklmnop"},"query_string":"access_token=x"},
           "message":"AIza"+"y"*35}
    scrubbed=observability._before_send(event,None)
    assert scrubbed["request"]["headers"]["Authorization"]=="[redacted]" and "query_string" not in scrubbed["request"]
    assert "AIza" not in scrubbed["message"]


def sqlite_engine(path):
    return create_engine(f"sqlite:///{path.as_posix()}")


def seeded_source(tmp_path):
    from backend.db import Base, load_models
    from backend.demo import seed
    from sqlalchemy.orm import Session as OrmSession
    load_models()
    source=sqlite_engine(tmp_path/"source.sqlite3")
    Base.metadata.create_all(source)
    with OrmSession(source) as db:
        seed(db)
        db.commit()
    return source


def counts(engine):
    from backend.db import Base
    with engine.connect() as connection:
        return {name:connection.execute(select(func.count()).select_from(table)).scalar()
                for name,table in Base.metadata.tables.items()}


def test_sqlite_copy_is_complete_idempotent_and_non_destructive(tmp_path):
    from backend.manage import copy_rows
    source=seeded_source(tmp_path)
    before=counts(source)
    target=sqlite_engine(tmp_path/"target.sqlite3")
    dry=copy_rows(source,target,dry_run=True)
    assert sum(item["would_insert"] or 0 for item in dry)==sum(before.values())
    first=copy_rows(source,target)
    assert counts(target)==before and sum(item["inserted"] for item in first)==sum(before.values())
    second=copy_rows(source,target,merge=True)
    assert sum(item["inserted"] for item in second)==0
    assert counts(source)==before
    with pytest.raises(SystemExit,match="already contains incidents"):
        copy_rows(source,target)
