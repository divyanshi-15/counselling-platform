"""Consent records. The wording lives here, next to its version, so a stored record always points at the exact text shown."""
from __future__ import annotations

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.auth import require_roles
from backend.app.db import get_db
from backend.app.models import ConsentRecord, User, UserRole
from backend.app.ratelimit import client_rate_limit

router = APIRouter(tags=["consents"])
Kind = Literal["online_sessions", "note_taker"]

TEXTS: dict[str, dict[str, dict[str, str]]] = {
    "online_sessions": {
        "en": {"title": "Online sessions", "text": (
            "I agree to have sessions by video. I will join from a private place. If the connection fails, my therapist will contact me to continue or "
            "rebook. Video is not suitable in an emergency: in a crisis I will call Tele-MANAS 14416 or my local emergency number.")},
        "hi": {"title": "ऑनलाइन सत्र", "text": (
            "मैं वीडियो से सत्र लेने के लिए सहमत हूँ। मैं किसी निजी जगह से जुड़ूँगा/जुड़ूँगी। कनेक्शन टूटने पर मेरे थेरेपिस्ट आगे बढ़ने या नया समय तय करने के लिए मुझसे संपर्क करेंगे। "
            "वीडियो आपात स्थिति के लिए नहीं है: संकट में मैं टेली-मानस 14416 या स्थानीय आपातकालीन नंबर पर कॉल करूँगा/करूँगी।")}},
    "note_taker": {
        "en": {"title": "AI note-taker", "text": (
            "Your therapist would like software to help write their session notes. The sound of this session is recorded, turned into text on this "
            "service's own computer, and then deleted. An AI service drafts notes from that text, and your therapist checks and edits them. You can say no, or "
            "stop it at any time, and your session continues as normal.")},
        "hi": {"title": "एआई नोट-टेकर", "text": (
            "आपके थेरेपिस्ट सत्र के नोट्स लिखने में सॉफ़्टवेयर की मदद लेना चाहते हैं। इस सत्र की आवाज़ रिकॉर्ड होगी, इसी सेवा के अपने कंप्यूटर पर लिखित रूप में बदली जाएगी और फिर हटा दी जाएगी। "
            "एक एआई सेवा उस लिखित रूप से नोट्स का मसौदा बनाती है, जिसे आपके थेरेपिस्ट जाँचते और सुधारते हैं। आप मना कर सकते हैं या इसे कभी भी रोक सकते हैं; आपका सत्र सामान्य रूप से चलता रहेगा।")}},
}
VERSIONS = {"online_sessions": "2026-12", "note_taker": "2026-12"}


class ConsentIn(BaseModel):
    kind: Literal["online_sessions"]  # the note-taker is agreed for one session at a time, inside that session
    granted: bool


class ConsentItem(BaseModel):
    kind: str
    version: str
    title: str
    text: str
    granted: bool
    decided_at: datetime | None = None


class ConsentsOut(BaseModel):
    items: list[ConsentItem]


def consent_text(kind: str, language: str) -> dict[str, str]:
    return TEXTS[kind].get(language, TEXTS[kind]["en"])


def record(db: Session, user_id: int, kind: str, granted: bool) -> ConsentRecord:
    row = ConsentRecord(user_id=user_id, kind=kind, version=VERSIONS[kind], granted=granted)
    db.add(row)
    db.flush()
    return row


def latest(db: Session, user_id: int, kind: str) -> ConsentRecord | None:
    return db.scalar(select(ConsentRecord).where(ConsentRecord.user_id == user_id, ConsentRecord.kind == kind).order_by(ConsentRecord.id.desc()).limit(1))


def has_consent(db: Session, user_id: int, kind: str) -> bool:
    row = latest(db, user_id, kind)
    return row is not None and row.granted and row.version == VERSIONS[kind]


def _items(db: Session, user: User) -> ConsentsOut:
    row = latest(db, user.id, "online_sessions")
    return ConsentsOut(items=[ConsentItem(kind="online_sessions", version=VERSIONS["online_sessions"], granted=has_consent(db, user.id, "online_sessions"),
                                          decided_at=row.created_at if row else None, **consent_text("online_sessions", user.language))])


@router.get("/client/consents", response_model=ConsentsOut, dependencies=[Depends(client_rate_limit)])
def my_consents(db: Session = Depends(get_db), user: User = Depends(require_roles(UserRole.client))) -> ConsentsOut:
    return _items(db, user)


@router.post("/client/consents", response_model=ConsentsOut, dependencies=[Depends(client_rate_limit)])
def decide_consent(payload: ConsentIn, db: Session = Depends(get_db), user: User = Depends(require_roles(UserRole.client))) -> ConsentsOut:
    if has_consent(db, user.id, payload.kind) != payload.granted or latest(db, user.id, payload.kind) is None:
        record(db, user.id, payload.kind, payload.granted)
        db.commit()
    return _items(db, user)
