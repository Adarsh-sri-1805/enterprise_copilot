"""In-process change signal for live (SSE) updates.

Workers run in the same process as the API, so committing a change to watched rows bumps a counter. SSE streams
query the database only when the counter moves (plus a slow periodic refresh), instead of every second.
"""
import threading

from sqlalchemy import event

_version=0
_lock=threading.Lock()


def version():
    return _version


def bump():
    global _version
    with _lock:
        _version+=1


def install(session_factory, watched):
    watched=tuple(watched)

    @event.listens_for(session_factory,"after_flush")
    def track(session, context):
        if any(isinstance(item,watched) for item in (*session.new,*session.dirty,*session.deleted)):
            session.info["live_changed"]=True

    @event.listens_for(session_factory,"after_commit")
    def committed(session):
        if session.info.pop("live_changed",False):
            bump()

    @event.listens_for(session_factory,"after_rollback")
    def rolled_back(session):
        session.info.pop("live_changed",None)
