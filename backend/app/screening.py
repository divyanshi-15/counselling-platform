"""Screening questionnaires: a therapist asks for one (or a client takes one themselves), the client answers in the app, and the
therapist reads the result. PHQ-9 item 9 above zero takes the crisis path, with no model involved. No result is a diagnosis."""
from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.auth import get_current_user, require_roles, require_therapist_of_client
from backend.app.clinical import assessment_total, phq9_item9_positive, raise_risk_alert
from backend.app.db import get_db, system_privileges
from backend.app.instruments import INSTRUMENTS, scale_results
from backend.app.models import Assessment, AvailabilitySlot, Booking, ScreeningRequest, TherapistProfile, User, UserRole
from backend.app.notifications import notify_user
from backend.app.ratelimit import client_rate_limit
from backend.app.safety import crisis_message

router = APIRouter(tags=["screening"])
Kind = Literal["PHQ9", "GAD7", "DASS21", "K10", "PCL5"]
NOT_A_DIAGNOSIS = "This is a screening result to talk over with a therapist. It is not a diagnosis."


class Option(BaseModel):
    score: int
    label: str


class InstrumentOut(BaseModel):
    type: str
    name: str
    about: str
    question: str
    items: list[str]
    options: list[Option]
    source: str


class InstrumentsOut(BaseModel):
    items: list[InstrumentOut]


class ScaleOut(BaseModel):
    name: str
    score: int
    max: int
    band: str | None = None  # only for the therapist


class ScreeningResult(BaseModel):
    id: int
    type: str
    name: str
    taken_at: datetime
    scales: list[ScaleOut]
    answers: list[int] | None = None  # only for the therapist
    item9_positive: bool = False


class OpenRequest(BaseModel):
    id: int
    type: str
    name: str
    about: str
    due_on: date | None = None
    created_at: datetime


class ScreeningsOut(BaseModel):
    open: list[OpenRequest]
    results: list[ScreeningResult]
    note: str = NOT_A_DIAGNOSIS


class AskIn(BaseModel):
    type: Kind
    due_on: date | None = None


class AnswersIn(BaseModel):
    type: Kind
    answers: list[int] = Field(max_length=40)


class SubmittedOut(BaseModel):
    status: Literal["saved", "crisis"]
    message: str | None = None
    result: ScreeningResult | None = None
    note: str = NOT_A_DIAGNOSIS


def _result(row: Assessment, *, clinical: bool) -> ScreeningResult:
    scales = [ScaleOut.model_validate(s if clinical else s | {"band": None}) for s in scale_results(row.type, row.item_scores)]
    return ScreeningResult(id=row.id, type=row.type, name=INSTRUMENTS[row.type].name, taken_at=row.taken_at, scales=scales,
                           answers=row.item_scores if clinical else None, item9_positive=clinical and phq9_item9_positive(row.type, row.item_scores))


def _list(db: Session, client_id: int, therapist_id: int | None) -> ScreeningsOut:
    requests = select(ScreeningRequest).where(ScreeningRequest.client_id == client_id, ScreeningRequest.assessment_id.is_(None))
    if therapist_id is not None:
        requests = requests.where(ScreeningRequest.therapist_user_id == therapist_id)
    rows = db.scalars(select(Assessment).where(Assessment.client_id == client_id).order_by(Assessment.taken_at.desc(), Assessment.id.desc()).limit(100)).all()
    return ScreeningsOut(
        open=[OpenRequest(id=r.id, type=r.type, name=INSTRUMENTS[r.type].name, about=INSTRUMENTS[r.type].about, due_on=r.due_on, created_at=r.created_at)
              for r in db.scalars(requests.order_by(ScreeningRequest.id))],
        results=[_result(r, clinical=therapist_id is not None) for r in rows])


def _treating_therapists(db: Session, client_id: int) -> list[int]:
    """Therapists with an upcoming or past booking, most recent first."""
    ids = db.scalars(select(TherapistProfile.user_id).join(AvailabilitySlot, AvailabilitySlot.therapist_id == TherapistProfile.id)
                     .join(Booking, Booking.availability_slot_id == AvailabilitySlot.id)
                     .where(Booking.client_id == client_id, Booking.status != "cancelled").order_by(Booking.id.desc())).all()
    return list(dict.fromkeys(ids))


@router.get("/screening/instruments", response_model=InstrumentsOut)
def list_instruments(_: User = Depends(get_current_user)) -> InstrumentsOut:
    return InstrumentsOut(items=[InstrumentOut(type=k, name=i.name, about=i.about, question=i.question, items=list(i.items), source=i.source,
                                               options=[Option(score=s, label=label) for s, label in i.options]) for k, i in INSTRUMENTS.items()])


@router.get("/clients/{client_id}/screenings", response_model=ScreeningsOut)
def client_screenings(client_id: int, db: Session = Depends(get_db), user: User = Depends(require_therapist_of_client)) -> ScreeningsOut:
    return _list(db, client_id, user.id)


@router.post("/clients/{client_id}/screenings", response_model=ScreeningsOut)
def ask_for_screening(client_id: int, payload: AskIn, db: Session = Depends(get_db), user: User = Depends(require_therapist_of_client)) -> ScreeningsOut:
    """Asking for one that is already waiting changes its due date."""
    waiting = select(ScreeningRequest).where(ScreeningRequest.client_id == client_id, ScreeningRequest.therapist_user_id == user.id,
                                             ScreeningRequest.type == payload.type, ScreeningRequest.assessment_id.is_(None))
    row = db.scalar(waiting)
    if row is None:
        row = ScreeningRequest(client_id=client_id, therapist_user_id=user.id, type=payload.type)
        db.add(row)
    row.due_on = payload.due_on
    notify_user(db, client_id, "screening", "/client/screening")
    try:
        db.commit()
    except IntegrityError:  # a double click: the other request made it
        db.rollback()
    return _list(db, client_id, user.id)


@router.delete("/clients/{client_id}/screenings/{request_id}", status_code=204, response_class=Response)
def withdraw_screening(client_id: int, request_id: int, db: Session = Depends(get_db), user: User = Depends(require_therapist_of_client)) -> Response:
    row = db.scalar(select(ScreeningRequest).where(ScreeningRequest.id == request_id, ScreeningRequest.client_id == client_id,
                                                   ScreeningRequest.therapist_user_id == user.id, ScreeningRequest.assessment_id.is_(None)))
    if row is None:
        raise HTTPException(status_code=404, detail="Request not found")
    db.delete(row)
    db.commit()
    return Response(status_code=204)


@router.get("/client/screenings", response_model=ScreeningsOut, dependencies=[Depends(client_rate_limit)])
def my_screenings(db: Session = Depends(get_db), user: User = Depends(require_roles(UserRole.client))) -> ScreeningsOut:
    return _list(db, user.id, None)


@router.post("/client/screenings", response_model=SubmittedOut, dependencies=[Depends(client_rate_limit)])
def submit_screening(payload: AnswersIn, db: Session = Depends(get_db), user: User = Depends(require_roles(UserRole.client))) -> SubmittedOut:
    try:
        total = assessment_total(payload.type, payload.answers)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Please answer every question") from exc
    crisis = phq9_item9_positive(payload.type, payload.answers)
    with system_privileges(db):  # clients may read their results but not write clinical rows directly
        row = Assessment(client_id=user.id, recorded_by=user.id, type=payload.type, item_scores=payload.answers, total=total, taken_at=datetime.now(timezone.utc))
        db.add(row)
        db.flush()
        asked = db.scalars(select(ScreeningRequest).where(ScreeningRequest.client_id == user.id, ScreeningRequest.type == payload.type,
                                                          ScreeningRequest.assessment_id.is_(None)).with_for_update()).all()
        for request in asked:
            request.assessment_id = row.id
        therapists = list(dict.fromkeys([r.therapist_user_id for r in asked] + _treating_therapists(db, user.id)[:1]))
        for therapist_id in therapists:
            notify_user(db, therapist_id, "screening_done", f"/therapist/clients/{user.id}")
            if crisis:
                raise_risk_alert(db, therapist_user_id=therapist_id, client_id=user.id, source="phq9_item9", source_id=row.id, match="PHQ-9 item 9 > 0")
        db.commit()
    if crisis:
        return SubmittedOut(status="crisis", message=crisis_message(user.language, alerted=bool(therapists)))
    return SubmittedOut(status="saved", result=_result(row, clinical=False))
