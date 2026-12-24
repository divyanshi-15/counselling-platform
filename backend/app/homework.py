"""Homework a therapist gives directly: a library exercise or a task in their own words, with a due date and feedback.
(Exercises suggested by the copilot still go through the approval inbox.)"""
from __future__ import annotations

from datetime import date, datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.auth import require_roles, require_therapist_of_client
from backend.app.db import get_db
from backend.app.exercises import OWN_TASK_TEMPLATE
from backend.app.models import Assignment, Checkin, Exercise, User, UserRole
from backend.app.notifications import notify_user

router = APIRouter(tags=["homework"])


class ExerciseLibraryItem(BaseModel):
    slug: str
    title: str
    title_hi: str | None = None
    questions: list[str]


class ExerciseLibraryOut(BaseModel):
    items: list[ExerciseLibraryItem]


class HomeworkIn(BaseModel):
    exercise: str | None = Field(default=None, max_length=64)
    title: str | None = Field(default=None, min_length=1, max_length=120)
    instructions: str | None = Field(default=None, max_length=2000)
    due_on: date | None = None

    @model_validator(mode="after")
    def _one_kind(self) -> HomeworkIn:
        if bool(self.exercise) == bool(self.title and self.title.strip()):
            raise ValueError("Choose a library exercise or write a title for your own task")
        return self


class Answer(BaseModel):
    question: str
    answer: str


class HomeworkResponse(BaseModel):
    id: int
    completed_at: datetime
    flagged: bool
    answers: list[Answer]
    feedback: str | None = None


class HomeworkItem(BaseModel):
    id: int
    title: str
    instructions: str | None = None
    status: str
    due_on: date | None = None
    overdue: bool
    assigned_at: datetime
    responses: list[HomeworkResponse]


class HomeworkOut(BaseModel):
    items: list[HomeworkItem]


class FeedbackIn(BaseModel):
    text: str = Field(min_length=1, max_length=2000)


def _items(db: Session, client_id: int, therapist_id: int) -> HomeworkOut:
    rows = db.execute(select(Assignment, Exercise).outerjoin(Exercise, Exercise.id == Assignment.exercise_id)
                      .where(Assignment.client_id == client_id, Assignment.therapist_user_id == therapist_id).order_by(Assignment.id.desc()).limit(100)).all()
    checkins: dict[int, list[Checkin]] = {}
    for c in db.scalars(select(Checkin).where(Checkin.assignment_id.in_([a.id for a, _ in rows])).order_by(Checkin.id.desc())):
        checkins.setdefault(c.assignment_id, []).append(c)
    today, items = datetime.now(timezone.utc).date(), []
    for a, e in rows:
        template: dict = e.template_en if e else OWN_TASK_TEMPLATE["en"]
        labels = {f["id"]: f["label"] for f in template["fields"]}
        items.append(HomeworkItem(
            id=a.id, title=e.title_en if e else a.title or "", instructions=a.instructions, status=a.status, due_on=a.due_on,
            overdue=a.status == "assigned" and a.due_on is not None and a.due_on < today, assigned_at=a.created_at,
            responses=[HomeworkResponse(id=c.id, completed_at=c.completed_at, flagged=c.flagged, feedback=c.feedback,
                                        answers=[Answer(question=labels.get(k, k), answer=str(v)) for k, v in c.responses_json.items()])
                       for c in checkins.get(a.id, [])]))
    return HomeworkOut(items=items)


@router.get("/exercises/library", response_model=ExerciseLibraryOut)
def library(db: Session = Depends(get_db), _: User = Depends(require_roles(UserRole.therapist))) -> ExerciseLibraryOut:
    return ExerciseLibraryOut(items=[ExerciseLibraryItem(slug=e.slug, title=e.title_en, title_hi=e.title_hi, questions=[f["label"] for f in e.template_en["fields"]])
                             for e in db.scalars(select(Exercise).order_by(Exercise.title_en))])


@router.get("/clients/{client_id}/homework", response_model=HomeworkOut)
def list_homework(client_id: int, db: Session = Depends(get_db), user: User = Depends(require_therapist_of_client)) -> HomeworkOut:
    return _items(db, client_id, user.id)


@router.post("/clients/{client_id}/homework", response_model=HomeworkOut)
def give_homework(client_id: int, payload: HomeworkIn, db: Session = Depends(get_db), user: User = Depends(require_therapist_of_client)) -> HomeworkOut:
    exercise = None
    if payload.exercise:
        exercise = db.scalar(select(Exercise).where(Exercise.slug == payload.exercise))
        if exercise is None:
            raise HTTPException(status_code=422, detail="That exercise is not in the library")
        open_one = select(Assignment.id).where(Assignment.client_id == client_id, Assignment.exercise_id == exercise.id, Assignment.status == "assigned")
        if db.scalar(open_one.limit(1)) is not None:
            raise HTTPException(status_code=409, detail="This exercise is already assigned and not finished yet")
    db.add(Assignment(client_id=client_id, therapist_user_id=user.id, exercise_id=exercise.id if exercise else None,
                      title=payload.title.strip() if payload.title else None, instructions=(payload.instructions or "").strip() or None, due_on=payload.due_on))
    notify_user(db, client_id, "homework", "/client")
    db.commit()
    return _items(db, client_id, user.id)


def _own(db: Session, client_id: int, assignment_id: int, user: User) -> Assignment:
    row = db.scalar(select(Assignment).where(Assignment.id == assignment_id, Assignment.client_id == client_id, Assignment.therapist_user_id == user.id))
    if row is None:
        raise HTTPException(status_code=404, detail="Homework not found")
    return row


@router.delete("/clients/{client_id}/homework/{assignment_id}", status_code=204, response_class=Response)
def take_back(client_id: int, assignment_id: int, db: Session = Depends(get_db), user: User = Depends(require_therapist_of_client)) -> Response:
    row = _own(db, client_id, assignment_id, user)
    if db.scalar(select(Checkin.id).where(Checkin.assignment_id == row.id).limit(1)) is not None:
        raise HTTPException(status_code=409, detail="The client has already answered this, so it stays in their file")
    db.delete(row)
    db.commit()
    return Response(status_code=204)


@router.post("/clients/{client_id}/homework/{assignment_id}/feedback", response_model=HomeworkOut)
def give_feedback(client_id: int, assignment_id: int, payload: FeedbackIn, db: Session = Depends(get_db),
                  user: User = Depends(require_therapist_of_client)) -> HomeworkOut:
    row = _own(db, client_id, assignment_id, user)
    checkin = db.scalar(select(Checkin).where(Checkin.assignment_id == row.id).order_by(Checkin.id.desc()).limit(1))
    if checkin is None:
        raise HTTPException(status_code=409, detail="The client has not answered this yet")
    checkin.feedback, checkin.feedback_at = payload.text.strip(), datetime.now(timezone.utc)
    notify_user(db, client_id, "homework_feedback", f"/client/exercise/{row.id}")
    db.commit()
    return _items(db, client_id, user.id)
