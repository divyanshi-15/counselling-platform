"""The questions a therapist asks before a first session, and the client's answers. Each set of answers keeps the questions
as they were asked, so editing the form never changes what an earlier client was asked."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import Field, model_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.auth import get_current_user, require_roles
from backend.app.bookings import booking_for_participant
from backend.app.clinical import raise_risk_alert, risk_alert_exists, risk_question, scan_client_text, text_digest
from backend.app.db import get_db, system_privileges
from backend.app.exercises import with_notice
from backend.app.models import IntakeForm, IntakeResponse, TherapistProfile, User, UserRole
from backend.app.ratelimit import client_rate_limit
from backend.app.safety import crisis_message
from backend.app.schemas import BaseModel, IntakeFormOut, IntakeResponseIn, IntakeResponseOut, IntakeSubmitOut

router = APIRouter(tags=["intake"])
MAX_QUESTIONS = 25
CHANGED = "Your therapist has just changed this form. Your answers are still here. Please check the questions and send it again."


class QuestionIn(BaseModel):
    id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,40}$")
    label: str = Field(min_length=1, max_length=300)
    type: Literal["text", "long_text", "yes_no", "choice"] = "long_text"
    required: bool = False
    options: list[str] = Field(default_factory=list, max_length=12)

    @model_validator(mode="after")
    def _sane(self) -> QuestionIn:
        self.label, self.options = self.label.strip(), [o.strip() for o in self.options]
        if not self.label:
            raise ValueError("Every question needs some words")
        if self.type != "choice":
            self.options = []
        elif len(self.options) < 2 or len(set(self.options)) != len(self.options) or not all(0 < len(o) <= 100 for o in self.options):
            raise ValueError(f'"{self.label[:40]}" needs at least two different choices')
        return self


class QuestionsIn(BaseModel):
    fields: list[QuestionIn] = Field(min_length=1, max_length=MAX_QUESTIONS)

    @model_validator(mode="after")
    def _once(self) -> QuestionsIn:
        if len({f.id for f in self.fields}) != len(self.fields):
            raise ValueError("Intake field ids must be unique")
        return self


class QuestionsOut(BaseModel):
    fields: list[QuestionIn]
    own: bool  # False: the standard questions, used until the therapist saves their own


# Used until a therapist writes their own questions, so the first client of a new therapist never meets an error.
FIRST_QUESTIONS = {
    "en": [("goals", "What would you like help with?", True), ("history", "Have you had counselling before? What helped, and what did not?", False),
           ("anything_else", "Is there anything else your therapist should know before you meet?", False)],
    "hi": [("goals", "आप किस बात में मदद चाहते हैं?", True), ("history", "क्या आपने पहले काउंसलिंग ली है? किससे मदद मिली, किससे नहीं?", False),
           ("anything_else", "मिलने से पहले आपके थेरेपिस्ट को और क्या पता होना चाहिए?", False)],
}


def _form(db: Session, profile: TherapistProfile, language: str | None = "en") -> list[dict]:
    with system_privileges(db):  # the caller was already checked as a participant in this booking
        form = db.scalar(select(IntakeForm).where(IntakeForm.therapist_id == profile.id))
    if form is not None:
        return form.fields_json
    return [{"id": i, "label": label, "required": needed, "type": "long_text"} for i, label, needed in FIRST_QUESTIONS["hi" if language == "hi" else "en"]]


def _my_profile(db: Session, user: User) -> TherapistProfile:
    profile = db.scalar(select(TherapistProfile).where(TherapistProfile.user_id == user.id))
    if profile is None:
        raise HTTPException(status_code=404, detail="Therapist profile not found")
    return profile


def _question(field: dict) -> QuestionIn:
    """Older forms name other kinds, or none; those are shown to clients as a text box."""
    kind = field.get("type")
    if kind not in ("text", "long_text", "yes_no", "choice"):
        kind = "long_text"
    return QuestionIn.model_validate({"id": field["id"], "label": field["label"], "type": kind, "required": bool(field.get("required")), "options": field.get("options") or []})


@router.get("/therapists/me/intake-form", response_model=QuestionsOut)
def my_intake_form(db: Session = Depends(get_db), user: User = Depends(require_roles(UserRole.therapist))) -> QuestionsOut:
    profile = _my_profile(db, user)
    own = db.scalar(select(IntakeForm.id).where(IntakeForm.therapist_id == profile.id)) is not None
    return QuestionsOut(fields=[_question(f) for f in _form(db, profile, user.language)], own=own)


@router.put("/therapists/me/intake-form", response_model=QuestionsOut)
def save_intake_form(payload: QuestionsIn, db: Session = Depends(get_db), user: User = Depends(require_roles(UserRole.therapist))) -> QuestionsOut:
    profile = _my_profile(db, user)
    fields = [f.model_dump() for f in payload.fields]
    form = db.scalar(select(IntakeForm).where(IntakeForm.therapist_id == profile.id).with_for_update())
    if form is None:
        db.add(IntakeForm(therapist_id=profile.id, fields_json=fields))
    else:
        form.fields_json, form.updated_at = fields, datetime.now(timezone.utc)
    try:
        db.commit()
    except IntegrityError as exc:  # saved twice at the same moment
        db.rollback()
        raise HTTPException(status_code=409, detail="Your form was just saved from somewhere else. Reload the page to see it.") from exc
    return QuestionsOut(fields=payload.fields, own=True)


@router.get("/bookings/{booking_id}/intake-form", response_model=IntakeFormOut)
def get_booking_intake_form(booking_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)) -> dict[str, object]:
    booking, _, profile = booking_for_participant(db, booking_id, current_user)
    return {"booking_id": booking.id, "fields": _form(db, profile, current_user.language)}


@router.post("/bookings/{booking_id}/intake-response", dependencies=[Depends(client_rate_limit)], response_model=IntakeSubmitOut)
def submit_booking_intake_response(booking_id: int, payload: IntakeResponseIn, db: Session = Depends(get_db),
                                   current_user: User = Depends(require_roles(UserRole.client))) -> dict[str, object]:
    booking, _, profile = booking_for_participant(db, booking_id, current_user)
    form = _form(db, profile, current_user.language)
    submitted = db.query(IntakeResponse).filter(IntakeResponse.booking_id == booking.id).first() is not None
    risk = scan_client_text(payload.answers) or risk_question(form, payload.answers)  # before validation: an incomplete form must not swallow a crisis
    fields = {field["id"]: field for field in form}
    unknown = set(payload.answers) - set(fields)
    missing = {i for i, f in fields.items() if f.get("required", False) and not str(payload.answers.get(i) or "").strip()}
    wrong = [f for i, f in fields.items() if (picks := {"yes_no": ["yes", "no"], "choice": f.get("options")}.get(str(f.get("type"))))
             and payload.answers.get(i) and payload.answers[i] not in picks]
    if risk and (submitted or unknown or missing or wrong):  # cannot be saved, but still stops and alerts
        key = f"risk:intake:{booking.id}:{text_digest(risk['text'])}"
        if not risk_alert_exists(db, key):
            raise_risk_alert(db, therapist_user_id=profile.user_id, client_id=current_user.id, source="intake_response",
                             source_id=None, match=risk["match"], text=risk["text"], dedupe_key=key)
            db.commit()
        return with_notice({"id": None, "booking_id": booking.id, "answers": payload.answers, "submitted_at": None,
                            "safety": {"flagged": True, "message": crisis_message(current_user.language)}})
    if submitted:
        raise HTTPException(status_code=409, detail="Intake response already submitted")
    if unknown or wrong:
        raise HTTPException(status_code=422, detail=CHANGED)
    if missing:
        raise HTTPException(status_code=422, detail=f"Please answer: {fields[sorted(missing)[0]]['label']}")
    response = IntakeResponse(booking_id=booking.id, client_id=current_user.id, answers_json=payload.answers, questions_json=form)
    db.add(response)
    try:
        db.flush()
        if risk:
            raise_risk_alert(db, therapist_user_id=profile.user_id, client_id=current_user.id,
                             source="intake_response", source_id=response.id, match=risk["match"], text=risk["text"])
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="Intake response already submitted") from exc
    db.refresh(response)
    return with_notice({"id": response.id, "booking_id": response.booking_id, "answers": response.answers_json,
                        "submitted_at": response.submitted_at.isoformat(),
                        "safety": {"flagged": bool(risk), "message": crisis_message(current_user.language) if risk else None}})


@router.get("/bookings/{booking_id}/intake-response", response_model=IntakeResponseOut)
def get_booking_intake_response(booking_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)) -> dict[str, object]:
    booking, _, profile = booking_for_participant(db, booking_id, current_user)
    response = db.query(IntakeResponse).filter(IntakeResponse.booking_id == booking.id).first()
    if response is None:
        raise HTTPException(status_code=404, detail="Intake response not found")
    return {"id": response.id, "booking_id": response.booking_id, "client_id": response.client_id, "answers": response.answers_json,
            "questions": response.questions_json or _form(db, profile), "submitted_at": response.submitted_at.isoformat()}
