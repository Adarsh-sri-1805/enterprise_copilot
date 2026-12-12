"""Operational commands. Run from the project root, for example:

    python -m backend.manage init-db
    python -m backend.manage check [--probe]
    python -m backend.manage migrate-sqlite --source runtime/workbench.sqlite3 [--dry-run] [--merge]
    python -m backend.manage reindex [--recreate]
    python -m backend.manage embedding-probe

None of these commands drop tables or delete database rows. `reindex --recreate` deletes and rebuilds only the
Qdrant collection, which is derived data that can always be rebuilt from the database.
"""
import argparse
import json
import sqlite3
import sys
from pathlib import Path

from sqlalchemy import create_engine, func, inspect, select, text

from backend.db import ROOT, URL, Base, check_database, engine, init_db, load_models


def cmd_init_db(args):
    created=init_db()
    print(json.dumps({"database":check_database(),"created_tables":created,
                      "total_tables":len(Base.metadata.tables)},indent=2))


def cmd_check(args):
    from backend.cache import get_cache
    from backend.embeddings import get_service
    from backend.vector_store import get_store

    report,ok={},True
    try:
        report["database"]=check_database()
        tables=set(inspect(engine).get_table_names())
        load_models()
        report["database"]["missing_tables"]=sorted(set(Base.metadata.tables)-tables)
        if report["database"]["dialect"]!="sqlite":
            with engine.connect() as connection:
                report["database"]["foreign_keys"]=connection.execute(text(
                    "SELECT COUNT(*) FROM information_schema.REFERENTIAL_CONSTRAINTS "
                    "WHERE CONSTRAINT_SCHEMA = DATABASE()")).scalar()
    except Exception as exc:
        ok=False
        report["database"]={"error":f"{type(exc).__name__}: {exc}"[:300]}
    try:
        store=get_store()
        store.validate_connection()
        report["vector_store"]={"location":store.location,"collection":store.collection,"exists":store.exists()}
        if report["vector_store"]["exists"]:
            report["vector_store"].update(points=store.count(),dimensions=store.vector_size())
    except Exception as exc:
        ok=False
        report["vector_store"]={"error":str(exc)[:300]}
    service=get_service()
    report["embeddings"]={"signature":service.signature,"api_key_set":bool(service.config.api_key)}
    if args.probe:
        try:
            report["embeddings"]["actual_dimensions"]=service.probe()
        except Exception as exc:
            ok=False
            report["embeddings"]["error"]=str(exc)[:300]
    cache=get_cache()
    report["cache"]={"configured":cache.configured,"reachable":cache.ping() if cache.configured else None}
    print(json.dumps(report,indent=2,default=str))
    return 0 if ok else 1


def copy_rows(source_engine, target_engine, dry_run=False, merge=False, batch=500):
    """Copy every row from a workbench SQLite database into the target database.

    Tables are copied parent-first. Rows whose primary key already exists in the target are skipped, so the copy
    can be resumed. Nothing in the source is modified, and nothing in the target is updated or deleted.
    """
    load_models()
    source_tables=set(inspect(source_engine).get_table_names())
    if not dry_run:
        Base.metadata.create_all(target_engine)
    target_tables=set(inspect(target_engine).get_table_names())
    if not merge:
        # Any application data counts (the demo seed creates assets, documents and logs but no incidents).
        # Bookkeeping rows written by init_db itself do not.
        bookkeeping={"app_locks","vector_index_state"}
        with target_engine.connect() as connection:
            populated=next((table.name for table in Base.metadata.sorted_tables
                            if table.name in target_tables and table.name not in bookkeeping
                            and connection.execute(select(func.count()).select_from(table)).scalar()), None)
        if populated:
            raise SystemExit(f"The target database already contains data (table {populated}). Migrate into an empty "
                             "database (run this before starting the app against it), or pass --merge to copy only "
                             "rows whose primary keys do not exist yet.")
    summary=[]
    for table in Base.metadata.sorted_tables:
        if table.name not in source_tables:
            summary.append({"table":table.name,"source_rows":0,"inserted":0,"note":"not in source"})
            continue
        source_columns={column["name"] for column in inspect(source_engine).get_columns(table.name)}
        columns=[column for column in table.columns if column.name in source_columns]
        keys=[column for column in table.primary_key.columns]
        with source_engine.connect() as connection:
            rows=[dict(row._mapping) for row in connection.execute(select(*columns))]
        existing=set()
        if table.name in target_tables:
            with target_engine.connect() as connection:
                existing={tuple(row) for row in connection.execute(select(*keys))}
        fresh=[row for row in rows if tuple(row[key.name] for key in keys) not in existing]
        if fresh and not dry_run:
            with target_engine.begin() as connection:
                for start in range(0,len(fresh),batch):
                    connection.execute(table.insert(),fresh[start:start+batch])
        summary.append({"table":table.name,"source_rows":len(rows),"inserted":0 if dry_run else len(fresh),
                        "would_insert":len(fresh) if dry_run else None,"skipped_existing":len(rows)-len(fresh)})
    return summary


def cmd_migrate_sqlite(args):
    source=Path(args.source)
    source=source if source.is_absolute() else ROOT / source
    if not source.exists():
        raise SystemExit(f"Source database not found: {source}")
    if URL.get_backend_name()=="sqlite" and Path(URL.database).resolve()==source.resolve():
        raise SystemExit("DATABASE_URL points at the source file. Set DATABASE_URL to the TiDB target first.")
    # Opened read-only (mode=ro): the migration can never write to, checkpoint or truncate the local database.
    # Stop the app first so the copy includes everything still sitting in the -wal file.
    source_uri=f"file:{source.resolve().as_posix()}?mode=ro"
    source_engine=create_engine("sqlite://",creator=lambda: sqlite3.connect(source_uri,uri=True))
    summary=copy_rows(source_engine,engine,dry_run=args.dry_run,merge=args.merge)
    if not args.dry_run:
        init_db()
    print(json.dumps({"source":str(source),"target":check_database(),"dry_run":args.dry_run,"tables":summary},
                     indent=2,default=str))
    print("Run `python -m backend.manage reindex` next so Qdrant holds vectors for the migrated knowledge base.",
          file=sys.stderr)


def cmd_reindex(args):
    from backend.retrieval import sync_index

    init_db()
    print(json.dumps(sync_index(recreate=args.recreate),indent=2))


def cmd_embedding_probe(args):
    from backend.embeddings import get_service

    service=get_service()
    dimensions=service.probe()
    print(json.dumps({"signature":service.signature,"actual_dimensions":dimensions},indent=2))


def main(argv=None):
    parser=argparse.ArgumentParser(prog="python -m backend.manage",description=__doc__,
                                   formatter_class=argparse.RawDescriptionHelpFormatter)
    commands=parser.add_subparsers(dest="command",required=True)
    commands.add_parser("init-db",help="Create missing tables (never drops or alters).").set_defaults(run=cmd_init_db)
    check=commands.add_parser("check",help="Check database, Qdrant, embeddings and cache configuration.")
    check.add_argument("--probe",action="store_true",help="Call the embedding API once to confirm dimensions.")
    check.set_defaults(run=cmd_check)
    migrate=commands.add_parser("migrate-sqlite",help="Copy a local SQLite workbench database into DATABASE_URL.")
    migrate.add_argument("--source",default="runtime/workbench.sqlite3")
    migrate.add_argument("--dry-run",action="store_true")
    migrate.add_argument("--merge",action="store_true",help="Allow a non-empty target; skip existing primary keys.")
    migrate.set_defaults(run=cmd_migrate_sqlite)
    reindex=commands.add_parser("reindex",help="Synchronize the Qdrant collection with the knowledge base.")
    reindex.add_argument("--recreate",action="store_true",
                         help="Delete and rebuild the collection (required after changing the embedding model).")
    reindex.set_defaults(run=cmd_reindex)
    commands.add_parser("embedding-probe",help="Confirm the embedding model's real output dimensions.") \
        .set_defaults(run=cmd_embedding_probe)
    args=parser.parse_args(argv)
    return args.run(args) or 0


if __name__=="__main__":
    from backend.observability import configure_logging

    configure_logging()
    sys.exit(main())
