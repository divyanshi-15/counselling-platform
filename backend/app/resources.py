"""The resource library: short articles and links written or chosen by therapists. Public ones appear on the practice page; the
rest are for clients they are shared with."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import Field, model_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.auth import get_optional_current_user, require_roles, require_therapist_of_client
from backend.app.billing import _profile
from backend.app.bookings import public_therapist_query
from backend.app.db import get_db, system_privileges
from backend.app.models import Resource, ResourceShare, TherapistProfile, User, UserRole
from backend.app.notifications import notify_user
from backend.app.ratelimit import client_rate_limit
from backend.app.safety import check_claims
from backend.app.schemas import BaseModel

router = APIRouter(tags=["resources"])
Topic = Literal["anxiety", "mood", "sleep", "stress", "relationships", "work_study", "grief", "parenting", "general"]
LIMIT = 200


class ResourceIn(BaseModel):
    title: str = Field(min_length=3, max_length=120)
    summary: str = Field(min_length=3, max_length=300)
    body: str | None = Field(default=None, max_length=10_000)
    url: str | None = Field(default=None, max_length=500)
    language: Literal["en", "hi"]
    topic: Topic
    public: bool = False

    @model_validator(mode="after")
    def _one_kind(self) -> ResourceIn:
        self.body, self.url = (self.body or "").strip() or None, (self.url or "").strip() or None
        if (self.body is None) == (self.url is None):
            raise ValueError("Write an article or give a link, not both")
        if self.url is not None:
            try:
                link = urlsplit(self.url)
                _ = link.port  # reading it checks it
            except ValueError:
                raise ValueError("This link does not work. Copy it again from the page.") from None
            if link.scheme != "https" or not link.hostname or "." not in link.hostname or link.username:
                raise ValueError("The link must start with https://")
        return self


class ResourceOut(BaseModel):
    id: int
    title: str
    summary: str
    body: str | None = None
    url: str | None = None
    language: str
    topic: str
    public: bool
    author: str
    mine: bool = False
    created_at: datetime


class ResourcesOut(BaseModel):
    items: list[ResourceOut]


class SharedOut(BaseModel):
    resource_id: int
    title: str
    shared_at: datetime
    opened_at: datetime | None


class SharedListOut(BaseModel):
    items: list[SharedOut]


def _present(db: Session, rows: list[Resource], viewer: User | None, *, full: bool = False) -> list[ResourceOut]:
    with system_privileges(db):  # the authors' names
        names = {i: n or "" for i, n in db.execute(select(User.id, User.name).where(User.id.in_({r.therapist_user_id for r in rows})))}
    return [ResourceOut(id=r.id, title=r.title, summary=r.summary, body=r.body if full else None, url=r.url, language=r.language, topic=r.topic, public=r.public,
                        author=names.get(r.therapist_user_id, ""), mine=viewer is not None and r.therapist_user_id == viewer.id, created_at=r.created_at) for r in rows]


# ---------- therapist ----------

therapist_only = require_roles(UserRole.therapist)


def _own(db: Session, resource_id: int, user: User) -> Resource:
    row = db.scalar(select(Resource).where(Resource.id == resource_id, Resource.therapist_user_id == user.id).with_for_update())
    if row is None:
        raise HTTPException(status_code=404, detail="Resource not found")
    return row


def _check(payload: ResourceIn) -> None:
    if not check_claims("\n".join(filter(None, (payload.title, payload.summary, payload.body)))):
        raise HTTPException(status_code=422, detail="Please do not promise a cure or guaranteed results")


@router.get("/therapists/me/resources", response_model=ResourcesOut)
def my_library(db: Session = Depends(get_db), user: User = Depends(therapist_only)) -> ResourcesOut:
    """Their own, and what colleagues in the same practice have published."""
    practice = _profile(db, user).practice_id
    rows = db.scalars(select(Resource).where((Resource.therapist_user_id == user.id) | (Resource.public.is_(True) & (Resource.practice_id == practice))).order_by(Resource.id.desc())).all()
    return ResourcesOut(items=_present(db, list(rows), user))


@router.post("/therapists/me/resources", response_model=ResourceOut)
def add_resource(payload: ResourceIn, db: Session = Depends(get_db), user: User = Depends(therapist_only)) -> ResourceOut:
    _check(payload)
    if (db.scalar(select(func.count(Resource.id)).where(Resource.therapist_user_id == user.id)) or 0) >= LIMIT:
        raise HTTPException(status_code=409, detail=f"Your library is full ({LIMIT} items)")
    row = Resource(therapist_user_id=user.id, **payload.model_dump())
    db.add(row)
    db.commit()
    return _present(db, [row], user, full=True)[0]


@router.put("/therapists/me/resources/{resource_id}", response_model=ResourceOut)
def change_resource(resource_id: int, payload: ResourceIn, db: Session = Depends(get_db), user: User = Depends(therapist_only)) -> ResourceOut:
    row = _own(db, resource_id, user)
    _check(payload)
    for field, value in payload.model_dump().items():
        setattr(row, field, value)
    db.commit()
    return _present(db, [row], user, full=True)[0]


@router.delete("/therapists/me/resources/{resource_id}", response_model=ResourcesOut)
def delete_resource(resource_id: int, db: Session = Depends(get_db), user: User = Depends(therapist_only)) -> ResourcesOut:
    db.delete(_own(db, resource_id, user))
    db.commit()
    return my_library(db, user)


@router.get("/clients/{client_id}/resources", response_model=SharedListOut)
def shared_with_client(client_id: int, db: Session = Depends(get_db), user: User = Depends(require_therapist_of_client)) -> SharedListOut:
    rows = db.execute(select(ResourceShare, Resource.title).join(Resource, Resource.id == ResourceShare.resource_id)
                      .where(ResourceShare.client_id == client_id, ResourceShare.therapist_user_id == user.id).order_by(ResourceShare.id.desc())).all()
    return SharedListOut(items=[SharedOut(resource_id=s.resource_id, title=title, shared_at=s.created_at, opened_at=s.opened_at) for s, title in rows])


@router.post("/clients/{client_id}/resources/{resource_id}", response_model=SharedListOut)
def share_resource(client_id: int, resource_id: int, db: Session = Depends(get_db), user: User = Depends(require_therapist_of_client)) -> SharedListOut:
    if resource_id not in {r.id for r in my_library(db, user).items}:
        raise HTTPException(status_code=404, detail="Resource not found")
    db.execute(select(Resource.id).where(Resource.id == resource_id).with_for_update())  # two clicks, one share
    if db.scalar(select(ResourceShare.id).where(ResourceShare.resource_id == resource_id, ResourceShare.client_id == client_id, ResourceShare.therapist_user_id == user.id)) is None:
        db.add(ResourceShare(resource_id=resource_id, client_id=client_id, therapist_user_id=user.id))
        notify_user(db, client_id, "resource", f"/resources/{resource_id}")
        db.commit()
    return shared_with_client(client_id, db, user)


# ---------- readers ----------

def _public(db: Session, therapist_id: int | None = None):
    authors = {row[0].user_id for row in public_therapist_query(db, therapist_id)}
    return select(Resource).where(Resource.public.is_(True), Resource.therapist_user_id.in_(authors))


@router.get("/resources", response_model=ResourcesOut)
def public_library(practice_id: int | None = Query(default=None), therapist_id: int | None = Query(default=None), db: Session = Depends(get_db)) -> ResourcesOut:
    q = _public(db, therapist_id).order_by(Resource.id.desc()).limit(100)
    return ResourcesOut(items=_present(db, list(db.scalars(q if practice_id is None else q.where(Resource.therapist_user_id.in_(select(TherapistProfile.user_id).where(TherapistProfile.practice_id == practice_id))))), None))


@router.get("/client/resources", dependencies=[Depends(client_rate_limit)], response_model=ResourcesOut)
def my_resources(db: Session = Depends(get_db), user: User = Depends(require_roles(UserRole.client))) -> ResourcesOut:
    rows = db.scalars(select(Resource).join(ResourceShare, ResourceShare.resource_id == Resource.id).where(ResourceShare.client_id == user.id).order_by(ResourceShare.id.desc())).all()
    return ResourcesOut(items=_present(db, list(dict.fromkeys(rows)), user))


@router.get("/resources/{resource_id}", response_model=ResourceOut)
def read_resource(resource_id: int, db: Session = Depends(get_db), user: User | None = Depends(get_optional_current_user)) -> ResourceOut:
    """Public ones for anyone; a private one only for its author and the clients it was shared with."""
    row = db.scalar(_public(db).where(Resource.id == resource_id))
    if user is not None:
        shares = [] if user.role != UserRole.client else db.scalars(select(ResourceShare).where(ResourceShare.resource_id == resource_id, ResourceShare.client_id == user.id)).all()
        if row is None:
            row = db.scalar(select(Resource).where(Resource.id == resource_id)) if shares else db.scalar(select(Resource).where(Resource.id == resource_id, Resource.therapist_user_id == user.id))
        if any(s.opened_at is None for s in shares):
            with system_privileges(db):  # a client cannot change a share; that they opened it is all that is noted
                for s in shares:
                    s.opened_at = s.opened_at or datetime.now(timezone.utc)
                db.commit()
    if row is None:
        raise HTTPException(status_code=404, detail="Resource not found")
    return _present(db, [row], user, full=True)[0]
