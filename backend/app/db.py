from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from backend.app.config import settings
from backend.app.logging_config import bind


class Base(DeclarativeBase):
    pass


engine = create_engine(settings.database_url, future=True, pool_pre_ping=True)  # a restarted database does not fail the next requests
SessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False, expire_on_commit=False)


# ---------- row-level security context (docs/adr/0003) ----------
# Every transaction tells Postgres who is asking (`SET LOCAL` via set_config(..., true)); the policies on tenant tables
# read it. Sessions opened by server code (jobs, scripts, handlers) are trusted "system". A request session starts as
# "anon" and becomes the signed-in user in the auth dependency, so a request that forgets a filter still cannot see
# another practice's rows, and a request with no identity sees nothing private.
SYSTEM_CONTEXT: dict[str, Any] = {"role": "system", "user_id": 0, "practice_ids": []}
ANON_CONTEXT: dict[str, Any] = {"role": "anon", "user_id": 0, "practice_ids": []}

_SET_CONTEXT = text("SELECT set_config('app.role', :role, true), set_config('app.user_id', :user_id, true), "
                    "set_config('app.practice_ids', :practice_ids, true)")


def _context_params(ctx: dict[str, Any]) -> dict[str, str]:
    return {"role": str(ctx["role"]), "user_id": str(ctx["user_id"]), "practice_ids": ",".join(str(i) for i in ctx["practice_ids"])}


@event.listens_for(Session, "after_begin")
def _apply_rls_context(session: Session, transaction: Any, connection: Any) -> None:
    connection.execute(_SET_CONTEXT, _context_params(session.info.get("rls") or SYSTEM_CONTEXT))


def set_rls_context(db: Session, ctx: dict[str, Any]) -> None:
    """Switch this session (and its open transaction) to a user's identity."""
    db.info["rls"] = ctx
    db.execute(_SET_CONTEXT, _context_params(ctx))
    if ctx["role"] not in ("system", "anon"):  # who this request is, for the log line (ids only)
        bind(user_id=ctx["user_id"], role=ctx["role"], practice_id=(ctx["practice_ids"] or [None])[0])


@contextmanager
def system_privileges(db: Session) -> Iterator[None]:
    """Run a few statements as trusted server code inside a user's request. Use it only for narrow internal steps the
    user must not be able to see or do directly, such as a client's crisis text raising an alert for their therapist."""
    previous = db.info.get("rls")
    if previous is None or previous.get("role") == "system":
        yield
        return
    set_rls_context(db, SYSTEM_CONTEXT)
    try:
        yield
    finally:
        set_rls_context(db, previous)


def get_db():
    db = SessionLocal()
    db.info["rls"] = ANON_CONTEXT
    try:
        yield db
    finally:
        db.close()
