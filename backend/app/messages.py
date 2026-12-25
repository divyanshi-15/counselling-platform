"""Messages between a client and their therapist. Encrypted at rest, and open only while they are working together. The safety
scan runs on everything a client writes; a hit answers with the fixed crisis text and alerts the therapist, who also sees the
message itself."""
from __future__ import annotations

import os
import secrets
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, Response, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import case, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.auth import require_roles, therapist_has_client
from backend.app.clinical import raise_risk_alert, risk_alert_exists, scan_client_text, text_digest
from backend.app.crypto import decrypt_bytes, encrypt_bytes
from backend.app.db import get_db, system_privileges
from backend.app.models import AvailabilitySlot, Booking, CasePlan, Message, MessageFile, TherapistProfile, User, UserRole
from backend.app.notifications import clear_notifications, notify_user
from backend.app.ratelimit import client_rate_limit, count_hit
from backend.app.safety import crisis_message
from backend.app.verification import clean_filename, read_upload, sniff, upload_dir

router = APIRouter(tags=["messages"], dependencies=[Depends(client_rate_limit)])
either = require_roles(UserRole.client, UserRole.therapist)
PAGE = 50
FILE_PURPOSE = "message_file"


def file_dir() -> Path:
    return upload_dir().parent / "messages"


class ThreadItem(BaseModel):
    user_id: int
    name: str
    last_at: datetime | None = None
    unread: int = 0


class ThreadsOut(BaseModel):
    items: list[ThreadItem]


class FileItem(BaseModel):
    id: int
    name: str
    size: int
    content_type: str


class MessageItem(BaseModel):
    id: int
    mine: bool
    text: str
    flagged: bool = False  # only for the therapist
    file: FileItem | None = None
    created_at: datetime
    read: bool


class ThreadOut(BaseModel):
    name: str
    items: list[MessageItem]  # oldest first
    more: bool
    can_write: bool


class MessageIn(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    key: str = Field(min_length=8, max_length=64)


class SentOut(BaseModel):
    status: Literal["sent", "crisis"]
    message: str | None = None


def _pair(user: User, other_id: int) -> tuple[int, int]:
    """(client id, therapist id)"""
    return (user.id, other_id) if user.role == UserRole.client else (other_id, user.id)


def _open(db: Session, client_id: int, therapist_id: int) -> bool:
    with system_privileges(db):
        return therapist_has_client(db, therapist_id, client_id)


def _thread(db: Session, user: User, other_id: int) -> tuple[int, int, bool]:
    """Past threads stay readable for both; a new message needs a current relationship."""
    client_id, therapist_id = _pair(user, other_id)
    writable = _open(db, client_id, therapist_id)
    if not writable and db.scalar(select(Message.id).where(Message.client_id == client_id, Message.therapist_user_id == therapist_id).limit(1)) is None:
        raise HTTPException(status_code=403, detail="Access denied")
    return client_id, therapist_id, writable


def _contacts(db: Session, user: User) -> set[int]:
    booked = select(Booking.client_id, TherapistProfile.user_id).join(AvailabilitySlot, AvailabilitySlot.id == Booking.availability_slot_id).join(
        TherapistProfile, TherapistProfile.id == AvailabilitySlot.therapist_id).where(Booking.status != "cancelled")
    planned = select(CasePlan.client_id, CasePlan.therapist_user_id)
    spoken = select(Message.client_id, Message.therapist_user_id).distinct()
    if user.role == UserRole.client:
        pairs = [booked.where(Booking.client_id == user.id), planned.where(CasePlan.client_id == user.id), spoken.where(Message.client_id == user.id)]
        return {t for q in pairs for _, t in db.execute(q)}
    pairs = [booked.where(TherapistProfile.user_id == user.id), planned.where(CasePlan.therapist_user_id == user.id),
             spoken.where(Message.therapist_user_id == user.id)]
    return {c for q in pairs for c, _ in db.execute(q)}


@router.get("/messages", response_model=ThreadsOut)
def threads(db: Session = Depends(get_db), user: User = Depends(either)) -> ThreadsOut:
    mine_is_client = user.role == UserRole.client
    me, other = (Message.client_id, Message.therapist_user_id) if mine_is_client else (Message.therapist_user_id, Message.client_id)
    theirs = "therapist" if mine_is_client else "client"
    stats = {o: (last, unread) for o, last, unread in db.execute(
        select(other, func.max(Message.created_at), func.sum(case((Message.sender.is_(None), 0), ((Message.sender == theirs) & Message.read_at.is_(None), 1), else_=0)))
        .where(me == user.id).group_by(other))}
    with system_privileges(db):  # names of the people they work with, and sessions at a practice that is no longer listed
        people = db.execute(select(User.id, User.name).where(User.id.in_(_contacts(db, user)))).all()
    items = [ThreadItem(user_id=i, name=name or "", last_at=stats.get(i, (None, 0))[0], unread=stats.get(i, (None, 0))[1] or 0) for i, name in people]
    never = datetime.min.replace(tzinfo=timezone.utc)
    return ThreadsOut(items=sorted(items, key=lambda i: (i.last_at or never, i.name), reverse=True))


@router.get("/messages/{other_id}", response_model=ThreadOut)
def read_thread(other_id: int, before: int | None = Query(default=None), db: Session = Depends(get_db), user: User = Depends(either)) -> ThreadOut:
    client_id, therapist_id, writable = _thread(db, user, other_id)
    q = select(Message).where(Message.client_id == client_id, Message.therapist_user_id == therapist_id)
    if before is not None:
        q = q.where(Message.id < before)
    rows = db.scalars(q.order_by(Message.id.desc()).limit(PAGE + 1)).all()
    role = "client" if user.role == UserRole.client else "therapist"
    files = {f.message_id: FileItem(id=f.id, name=f.filename, size=f.size, content_type=f.content_type) for f in db.scalars(
        select(MessageFile).where(MessageFile.message_id.in_([m.id for m in rows])))}
    with system_privileges(db):
        name = db.scalar(select(User.name).where(User.id == other_id)) or ""
    return ThreadOut(name=name, more=len(rows) > PAGE, can_write=writable, items=[
        MessageItem(id=m.id, mine=m.sender == role, text=m.text, flagged=m.flagged and role == "therapist", created_at=m.created_at, read=m.read_at is not None, file=files.get(m.id))
        for m in reversed(rows[:PAGE])])


@router.post("/messages/{other_id}/read", response_model=ThreadsOut)
def mark_thread_read(other_id: int, db: Session = Depends(get_db), user: User = Depends(either)) -> ThreadsOut:
    client_id, therapist_id, _ = _thread(db, user, other_id)
    theirs = "therapist" if user.role == UserRole.client else "client"
    with system_privileges(db):  # a client may only write their own messages, but may mark the therapist's as read
        db.execute(update(Message).where(Message.client_id == client_id, Message.therapist_user_id == therapist_id, Message.sender == theirs,
                                         Message.read_at.is_(None)).values(read_at=datetime.now(timezone.utc)))
        clear_notifications(db, user.id, "message", f"/{'client' if theirs == 'therapist' else 'therapist'}/messages/{other_id}")
        db.commit()
    return threads(db, user)


@router.post("/messages/{other_id}", response_model=SentOut)
def send_message(other_id: int, payload: MessageIn, db: Session = Depends(get_db), user: User = Depends(either)) -> SentOut:
    return _send(db, user, other_id, payload.text, payload.key)


@router.post("/messages/{other_id}/file", response_model=SentOut)
def send_file(other_id: int, request: Request, key: Annotated[str, Form(min_length=8, max_length=64)], file: Annotated[UploadFile, File()],
              text: Annotated[str, Form(max_length=4000)] = "", db: Session = Depends(get_db), user: User = Depends(either)) -> SentOut:
    """A PDF, JPG or PNG up to 5 MB. Words and the file's name are checked like any message; what is inside the file is not."""
    _thread(db, user, other_id)
    if user.role == UserRole.client and scan_client_text(text):  # a problem with the file must never hide the words
        return _send(db, user, other_id, text, key)
    if not count_hit("message_file", str(user.id), 30, 86400):
        raise HTTPException(status_code=429, detail="You have sent many files today. Please try again tomorrow.")
    data = read_upload(request, file)
    name = clean_filename(file.filename or "file")
    return _send(db, user, other_id, text, key, Upload(name, sniff(data, name), data))


@router.get("/messages/{other_id}/files/{file_id}", response_class=Response)
def open_file(other_id: int, file_id: int, db: Session = Depends(get_db), user: User = Depends(either)) -> Response:
    client_id, therapist_id, _ = _thread(db, user, other_id)
    row = db.scalar(select(MessageFile).where(MessageFile.id == file_id, MessageFile.client_id == client_id, MessageFile.therapist_user_id == therapist_id))
    path = file_dir() / row.storage_key if row is not None else None
    if row is None or path is None or not path.is_file():
        raise HTTPException(status_code=404, detail="File not found")
    return Response(decrypt_bytes(path.read_bytes(), FILE_PURPOSE), media_type=row.content_type, headers={
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(row.filename)}", "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})


@dataclass(frozen=True)
class Upload:
    name: str
    content_type: str
    data: bytes


def _send(db: Session, user: User, other_id: int, text: str, key: str, upload: Upload | None = None) -> SentOut:
    client_id, therapist_id, writable = _thread(db, user, other_id)
    from_client = user.role == UserRole.client
    hit = scan_client_text([text, *([os.path.splitext(upload.name)[0].replace("_", " ").replace("-", " ")] if upload else [])]) if from_client else None
    crisis = SentOut(status="crisis", message=crisis_message(user.language)) if hit else None
    alert_key = f"risk:message:{client_id}:{therapist_id}:{key}:{text_digest(hit['text'])}" if hit else ""
    if not writable and hit is None:
        raise HTTPException(status_code=409, detail="You are not working together at the moment, so new messages cannot be sent")
    row = Message(client_id=client_id, therapist_user_id=therapist_id, sender="client" if from_client else "therapist", text=text.strip(),
                  flagged=bool(hit), client_key=key)
    db.add(row)
    try:
        db.flush()
    except IntegrityError:  # the same message sent again after a lost reply
        db.rollback()
        if hit and not risk_alert_exists(db, alert_key):  # different words under a key that was already used
            raise_risk_alert(db, therapist_user_id=therapist_id, client_id=client_id, source="message", source_id=None, match=hit["match"], text=hit["text"], dedupe_key=alert_key)
            db.commit()
        return crisis or SentOut(status="sent")
    stored = None
    if upload is not None:
        stored = file_dir() / secrets.token_hex(16)
        try:
            stored.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            stored.write_bytes(encrypt_bytes(upload.data, FILE_PURPOSE))
            stored.chmod(0o600)
        except OSError:
            stored.unlink(missing_ok=True)
            if hit is None:
                raise
            stored = None  # the disk is full: the words and the alert matter more than the file
    if upload is not None and stored is not None:
        db.add(MessageFile(message_id=row.id, client_id=client_id, therapist_user_id=therapist_id, sender=row.sender, filename=upload.name, content_type=upload.content_type,
                           size=len(upload.data), storage_key=stored.name))
    if hit:
        raise_risk_alert(db, therapist_user_id=therapist_id, client_id=client_id, source="message", source_id=row.id, match=hit["match"], text=hit["text"], dedupe_key=alert_key)
    notify_user(db, therapist_id if from_client else client_id, "message", f"/{'therapist' if from_client else 'client'}/messages/{user.id}")
    try:
        db.commit()
    except Exception:
        if stored is not None:
            stored.unlink(missing_ok=True)
        raise
    return crisis or SentOut(status="sent")
