from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Annotated, Literal

from pydantic import BaseModel as _PydBase
from pydantic import ConfigDict, EmailStr, Field, field_validator


class BaseModel(_PydBase):
    """Request/response base: unknown fields (role, verified, owner_id...) are rejected, never ignored."""

    model_config = ConfigDict(extra="forbid")


# Argon2 reads the whole password, so an upper bound keeps a huge one from being used to burn CPU.
NewPassword = Annotated[str, Field(min_length=8, max_length=200)]


Short = Annotated[str, Field(min_length=1, max_length=120)]


class UserCreate(BaseModel):
    email: EmailStr
    password: NewPassword
    role: Literal["client", "therapist", "practice_owner"] = "client"
    language: Literal["en", "hi"] = "en"
    name: str | None = Field(default=None, max_length=150)


class UserLogin(BaseModel):
    email: EmailStr
    password: str = Field(max_length=200)


class PasswordForgotIn(BaseModel):
    email: EmailStr


class PasswordResetIn(BaseModel):
    token: str = Field(min_length=20, max_length=200)
    new_password: NewPassword


class PasswordChangeIn(BaseModel):
    current_password: str = Field(default="", max_length=200)  # empty only for an account that has none yet
    new_password: NewPassword


class AccountUpdateIn(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=150)
    language: Literal["en", "hi"] | None = None


class UserOut(BaseModel):
    id: int
    email: str
    role: str
    language: str
    name: str | None = None
    email_verified: bool = False
    has_password: bool = True
    needs_two_step: bool = False  # their practice requires two-step login and they have not turned it on


class PracticeDraft(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    location: str = Field(max_length=200)
    languages: list[Short] = Field(default_factory=list, max_length=10)
    specialties: list[Short] = Field(default_factory=list, max_length=20)
    approaches: list[Short] = Field(default_factory=list, max_length=20)
    fee_range: str = Field(default="2000-3000", max_length=60)
    tone: str = Field(default="warm and calm", max_length=200)
    session_type: str = Field(default="online", max_length=60)
    tagline: str | None = Field(default=None, max_length=300)


class PracticeOut(BaseModel):
    id: int
    name: str
    slug: str
    status: str
    verified: bool
    page_json: dict[str, object]


class TherapistProfileIn(BaseModel):
    bio: str = Field(default="", max_length=2000)
    approaches: list[Short] = Field(default_factory=list, max_length=10)
    languages: list[Short] = Field(default_factory=list, max_length=10)
    fee: int = Field(gt=0, le=100_000)


class AvailabilitySlotIn(BaseModel):
    starts_at: datetime
    ends_at: datetime


class BookingIn(BaseModel):
    availability_slot_id: int


class IntakeResponseIn(BaseModel):
    answers: dict[str, object]


class MessageResponse(BaseModel):
    message: str


class SessionNotesIn(BaseModel):
    raw_notes: str = Field(min_length=1, max_length=50000)
    source: Literal["typed", "transcript"] = "typed"


class AssessmentIn(BaseModel):
    type: Literal["PHQ9", "GAD7", "DASS21", "K10", "PCL5"]
    item_scores: list[int] = Field(max_length=50)
    taken_at: datetime | None = None

    @field_validator("taken_at")
    @classmethod
    def _real_day(cls, value: datetime | None) -> datetime | None:
        if value is not None:
            value = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
            if value.year < 2000 or value > datetime.now(timezone.utc) + timedelta(days=1):
                raise ValueError("Choose the day it was taken")
        return value


class CaseGoal(BaseModel):
    id: str = Field(min_length=1, max_length=40)
    text: str = Field(min_length=1, max_length=500)


class CasePlanIn(BaseModel):
    approach: str = Field(min_length=1, max_length=32)
    formulation_text: str = Field(min_length=1, max_length=20000)
    goals: list[CaseGoal] = Field(default_factory=list, max_length=12)
    approve: bool = False


# ---------- responses (client-facing endpoints) ----------

class _Out(_PydBase):
    model_config = ConfigDict(extra="ignore")


class Notice(_Out):
    notice: str
    crisis_line: str


class PracticeRef(_Out):
    id: int
    name: str
    slug: str


class DashboardTherapist(_Out):
    id: int
    name: str | None = None
    bio: str | None = None
    approaches: list[str] | None = None
    languages: list[str] | None = None
    fee: int | None = None
    practice: PracticeRef


class UpcomingSession(_Out):
    id: int
    starts_at: str
    ends_at: str
    status: str
    can_change: bool = False  # the client can still cancel or move it themselves
    late_fee: int | None = None  # see schedule.ClientBooking


class ApprovedExercise(_Out):
    assignment_id: int
    exercise: str
    title: str
    status: str
    assigned_at: str
    due_on: str | None = None
    feedback: str | None = None


class ClientDashboardOut(Notice):
    practice: PracticeRef | None
    therapist: DashboardTherapist | None
    upcoming_session: UpcomingSession | None
    approved_exercises: list[ApprovedExercise]


class AssignmentsOut(Notice):
    items: list[ApprovedExercise]


class TemplateField(_Out):
    model_config = ConfigDict(extra="allow")
    id: str
    label: str
    type: str | None = None
    required: bool | None = None


class ExerciseTemplate(_Out):
    model_config = ConfigDict(extra="allow")
    fields: list[TemplateField]


class ExerciseTemplateOut(Notice):
    assignment_id: int
    exercise: str
    title: str
    status: str
    template: ExerciseTemplate
    instructions: str | None = None
    due_on: str | None = None
    feedback: str | None = None


class CheckinOut(Notice):
    status: Literal["saved", "crisis"]
    message: str | None = None
    checkin_id: int | None = None
    completed_at: str | None = None


class SlotOut(_Out):
    id: int
    starts_at: str
    ends_at: str


class MySlotOut(_Out):
    id: int
    starts_at: str
    ends_at: str
    booked: bool = False
    elsewhere: bool = False  # busy in Google Calendar, so clients are not offered it


class MySlotsOut(_Out):
    items: list[MySlotOut]


class AvailabilityOut(_Out):
    items: list[SlotOut]


class BookingOut(_Out):
    id: int
    status: str
    therapist_id: int
    starts_at: str
    ends_at: str
    confirmation_email: str


class BookingChangeOut(_Out):
    id: int
    status: str
    starts_at: str
    ends_at: str


class IntakeField(_Out):
    model_config = ConfigDict(extra="allow")
    id: str
    label: str
    type: str | None = None
    required: bool | None = None
    options: list[str] | None = None


class IntakeFormOut(_Out):
    booking_id: int
    fields: list[IntakeField]


class IntakeSafety(_Out):
    flagged: bool
    message: str | None = None


class IntakeSubmitOut(Notice):
    id: int | None = None  # null when a safety hit stopped answers that could not be saved
    booking_id: int
    answers: dict[str, object]
    submitted_at: str | None = None
    safety: IntakeSafety


class IntakeResponseOut(_Out):
    id: int
    booking_id: int
    client_id: int
    answers: dict[str, object]
    questions: list[IntakeField]  # as they were asked
    submitted_at: str


# ---------- responses (therapist-facing endpoints) ----------

class TherapistProfileOut(_Out):
    id: int
    practice_id: int | None = None
    practice_name: str | None = None
    bio: str | None = None
    approaches: list[str] | None = None
    languages: list[str] | None = None
    fee: int | None = None
    verified: bool
    specialisations: list[str] | None = None
    years_experience: int | None = None
    verification_status: str = "draft"
    reviewer_note: str | None = None
    submitted_at: datetime | None = None
    reviewed_at: datetime | None = None


class PersonRef(_Out):
    id: int
    name: str | None = None


class TherapistBookingItem(_Out):
    id: int
    status: str
    starts_at: str
    ends_at: str
    client: PersonRef


class TherapistBookingsOut(_Out):
    items: list[TherapistBookingItem]


class SessionSafety(_Out):
    flagged: bool
    message: str | None = None


class SessionNotesOut(_Out):
    id: int
    booking_id: int
    client_id: int
    source: str
    raw_notes: str
    structured: dict[str, object] | None = None
    structured_status: str
    risk_flag: bool
    updated_at: str
    safety: SessionSafety | None = None


class AssessmentOut(_Out):
    id: int
    type: str
    total: int
    item_scores: list[int]
    taken_at: str
    risk_alert: bool | None = None


class AssessmentsOut(_Out):
    items: list[AssessmentOut]


class CasePlanOut(_Out):
    id: int
    client_id: int
    version: int
    approach: str
    formulation_text: str
    goals: list[CaseGoal]
    approved_at: str | None = None
    created_at: str
    update_notes: str | None = None
    update_notes_label: str | None = None  # "AI-drafted, approved by <therapist> on <date>"


class CasePlansOut(_Out):
    items: list[CasePlanOut]


class BriefingSuggestion(_Out):
    text: str
    chunk_ids: list[int] = []
    note_quotes: list[str] = []
    label: Literal["SUPPORTED", "INFERRED"] | None = None
    support_note: str | None = None
    already_assigned: dict[str, object] | None = None
    follow_up_note: str | None = None


class RetrievedRef(_Out):
    id: int
    title: str
    similarity: float | None = None


class ScorePoint(_Out):
    taken_at: str
    total: int


class ScoreSeries(_Out):
    latest: int
    first: int
    count: int
    change: int
    series: list[ScorePoint] = []


class ScoresOut(_Out):
    ids: list[int] = []
    item9_positive: bool = False
    PHQ9: ScoreSeries | None = None
    GAD7: ScoreSeries | None = None


class BriefingBody(_Out):
    client_id: int
    session_starts_at: str
    status: str
    summary: str
    summary_label: str | None = None
    risk_flags: list[str] = []
    scores: ScoresOut = ScoresOut()
    plan: dict[str, object] | None = None
    retrieved: list[RetrievedRef] = []
    suggestions: list[BriefingSuggestion] = []
    mood_trend: dict[str, object] | None = None


class BriefingItem(_Out):
    id: int
    client_id: int
    status: str
    run_id: str
    briefing: BriefingBody
    created_at: str


class BriefingsOut(_Out):
    items: list[BriefingItem]


class PrepareDayItem(_Out):
    client_id: int
    briefing_id: int | None = None
    pending_action_id: int | None = None
    status: str | None = None
    reused: bool
    error: str | None = None


class PrepareDayOut(_Out):
    items: list[PrepareDayItem]


class OvernightFlag(_Out):
    client_id: int
    findings: list[str]


class OvernightOut(_Out):
    run_id: str
    summary: str
    clients_checked: int
    flagged: list[OvernightFlag]
    drafted: int


class OvernightClient(_Out):
    client_id: int
    name: str | None = None
    scores: ScoresOut
    findings: list[str] = []
    evidence: dict[str, object] = {}


class OvernightStatusOut(_Out):
    ran_at: str | None = None
    last_summary: str | None = None
    clients_checked: int
    needs_attention: int
    clients: list[OvernightClient]


class PendingActionOut(_Out):
    id: int
    type: str
    status: str
    practice_id: int
    idempotency_key: str
    decided_by: int | None = None
    decided_at: str | None = None


class ClientView(_Out):
    """Exactly what the client would see if this action is approved."""
    kind: Literal["exercise", "journey", "nothing"]
    title: str | None = None
    fields: list[str] = []
    note: str


class PlanSnapshot(_Out):
    approach: str | None = None
    goals: list[str] = []
    formulation: str = ""
    update_notes: str | None = None
    update_notes_label: str | None = None


class PlanDiff(_Out):
    """Case plan before and after approving an apply_plan_update action (server-computed, same code as the apply)."""
    before: PlanSnapshot
    after: PlanSnapshot
    changed: list[str]  # subset of approach, goals, formulation, update_notes
    stale: bool = False  # the plan changed since the draft; approving will be refused


class TherapistActionItem(PendingActionOut):
    payload: dict[str, object]
    client_name: str | None = None
    client_view: ClientView
    diff: PlanDiff | None = None


class TherapistActionsOut(_Out):
    items: list[TherapistActionItem]


class AlertItem(_Out):
    id: int
    client_id: int
    client_name: str | None = None
    type: str
    priority: str
    payload: dict[str, object]
    acknowledged: bool
    acknowledged_at: str | None = None
    created_at: str


class AlertsOut(_Out):
    items: list[AlertItem]


class AgentRunItem(_Out):
    run_id: str
    step: int
    tool: str
    summary: str
    created_at: str


class AgentRunsOut(_Out):
    items: list[AgentRunItem]


# ---------- owner / admin responses ----------

class PracticeItemOut(_Out):
    id: int
    name: str
    slug: str
    status: str
    verified: bool
    page: dict[str, object]


class PracticesOut(_Out):
    items: list[PracticeItemOut]


class OwnerActionItem(PendingActionOut):
    payload: dict[str, object]


class OwnerActionsOut(_Out):
    items: list[OwnerActionItem]


class PracticeDraftOut(_Out):
    id: int
    status: str
    slug: str
    page: dict[str, object]
    run_id: str | None = None
    pending_action: PendingActionOut


class AdminTherapistItem(_Out):
    id: int
    name: str | None = None
    practice_id: int | None = None
    practice_name: str | None = None
    verified: bool
    verification_status: str = "draft"


class AdminTherapistsOut(_Out):
    items: list[AdminTherapistItem]


class PublicService(_Out):
    title: str = ""
    description: str = ""


class PublicFaq(_Out):
    question: str = ""
    answer: str = ""


class PublicPracticePage(_Out):
    tagline: str = ""
    about: str = ""
    location: str = ""
    services: list[PublicService] = []
    faq: list[PublicFaq] = []
    what_to_expect: list[str] = []
    languages: list[str] = []
    specialties: list[str] = []
    approaches: list[str] = []
    fee_range: str = ""
    session_type: str = ""


class PublicPractice(_Out):
    id: int
    name: str
    slug: str
    verified: bool
    page: PublicPracticePage


class PublicPracticeItem(PublicPractice):
    status: str


class PublicPracticesOut(_Out):
    items: list[PublicPracticeItem]
    total: int


class PublicPracticeDetailOut(_Out):
    practice: PublicPractice


class PublicTherapist(_Out):
    id: int
    name: str | None = None
    bio: str | None = None
    approaches: list[str] = []
    languages: list[str] = []
    fee: int | None = None
    credentials: str = ""
    years_experience: int = 0
    rating: float | None = None
    review_count: int = 0
    specialisations: list[str] = []
    practice: PracticeRef


class PublicTherapistsOut(_Out):
    items: list[PublicTherapist]
