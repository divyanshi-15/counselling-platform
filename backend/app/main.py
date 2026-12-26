from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import threading
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from uuid import uuid4

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app import fake_llm, job_handlers, jobs, outbox, request_guard, transcribe  # noqa: F401  (job_handlers registers job kinds)
from backend.app.accounts import router as accounts_router
from backend.app.admin_queue import router as admin_queue_router
from backend.app.agents.ask import router as ask_router
from backend.app.agents.copilot import CopilotError, prepare_my_day
from backend.app.agents.launch import run_launch_agent
from backend.app.agents.monitor import overnight_status, run_overnight_check
from backend.app.analytics import router as analytics_router
from backend.app.audit import router as audit_router
from backend.app.auth import (
    get_current_user,
    require_roles,
    require_therapist_of_client,
    therapist_has_client,
)
from backend.app.billing import router as billing_router
from backend.app.bookings import booking_for_participant, public_therapist_query, therapist_payload
from backend.app.bookings import router as bookings_router
from backend.app.braindump import DraftEdit
from backend.app.braindump import router as braindump_router
from backend.app.calls import router as calls_router
from backend.app.care_record import router as care_record_router
from backend.app.clinical import assessment_total, crisis_heard, phq9_item9_positive, raise_risk_alert, scan_client_text
from backend.app.consents import router as consents_router
from backend.app.contact import router as contact_router
from backend.app.crypto import assert_keys_configured
from backend.app.db import engine, get_db, system_privileges
from backend.app.erasure import router as erasure_router
from backend.app.exercises import router as exercises_router
from backend.app.exercises import template_for
from backend.app.front_desk import router as front_desk_router
from backend.app.gateway import router as gateway_router
from backend.app.google_calendar import router as google_calendar_router
from backend.app.groupcalls import router as groupcalls_router
from backend.app.groups import router as groups_router
from backend.app.homework import router as homework_router
from backend.app.intake import router as intake_router
from backend.app.jobs_api import router as jobs_router
from backend.app.journeys import approve_journey_draft
from backend.app.journeys import router as journeys_router
from backend.app.launch_flow import apply_launch_plan
from backend.app.launch_flow import router as launch_router
from backend.app.launchpad import router as launchpad_router
from backend.app.llm_budget import llm_scope
from backend.app.logging_config import configure_logging, end_context, start_context
from backend.app.matching import router as matching_router
from backend.app.messages import router as messages_router
from backend.app.models import (
    AgentRun,
    Alert,
    Assessment,
    Assignment,
    AuditLog,
    Booking,
    CasePlan,
    CopilotBriefing,
    Exercise,
    PendingAction,
    Practice,
    TherapistProfile,
    TherapySession,
    User,
    UserRole,
)
from backend.app.move_in import router as move_in_router
from backend.app.notetaker import router as notetaker_router
from backend.app.notifications import notify_user
from backend.app.notifications import router as notifications_router
from backend.app.packages import router as packages_router
from backend.app.plans import router as plans_router
from backend.app.practice_setup import generate_unique_slug as _generate_unique_slug
from backend.app.practice_setup import router as practice_setup_router
from backend.app.programme_billing import router as programme_billing_router
from backend.app.programmes import router as programmes_router
from backend.app.reach import router as reach_router
from backend.app.redis_client import redis_status
from backend.app.resources import router as resources_router
from backend.app.reviews import router as reviews_router
from backend.app.safety import check_claims, clinical_output_violations, warm_up
from backend.app.schedule import router as schedule_router
from backend.app.schemas import (
    AdminTherapistsOut,
    AgentRunsOut,
    AlertItem,
    AlertsOut,
    AssessmentIn,
    AssessmentOut,
    AssessmentsOut,
    BriefingsOut,
    CasePlanIn,
    CasePlanOut,
    CasePlansOut,
    OvernightOut,
    OvernightStatusOut,
    OwnerActionsOut,
    PendingActionOut,
    PracticeDraft,
    PracticeDraftOut,
    PracticesOut,
    PrepareDayOut,
    PublicPracticeDetailOut,
    PublicPracticesOut,
    PublicTherapist,
    PublicTherapistsOut,
    SessionNotesIn,
    SessionNotesOut,
    TherapistActionsOut,
    TherapistProfileIn,
    TherapistProfileOut,
)
from backend.app.screening import router as screening_router
from backend.app.security import assert_safe_secrets, is_cross_site_write
from backend.app.session_checks import router as session_checks_router
from backend.app.session_notes import save_notes, session_payload, therapist_booking
from backend.app.signin import router as signin_router
from backend.app.sites import router as sites_router
from backend.app.skills import router as skills_router
from backend.app.verification import _practice_name, ensure_profile, profile_dict
from backend.app.verification import router as verification_router
from backend.app.waitlist import router as waitlist_router


@asynccontextmanager
async def lifespan(_: FastAPI):
    fake_llm.assert_safe_config()
    assert_safe_secrets()
    assert_keys_configured()
    transcribe.assert_safe_config()
    if os.getenv("WARM_SAFETY_MODEL", "1") == "1":
        threading.Thread(target=warm_up, name="warm-up", daemon=True).start()  # the app answers requests meanwhile
    yield


configure_logging()
# The interactive API docs are for development; a production site does not publish its route list.
_docs: dict[str, None] = {"docs_url": None, "redoc_url": None, "openapi_url": None} if os.getenv("APP_ENV") == "production" else {}
app = FastAPI(title="Counselling Practice Platform", lifespan=lifespan, root_path="/api", **_docs)
request_log = logging.getLogger("saarthi.request")


@app.middleware("http")
async def request_context(request: Request, call_next):
    """One log line per request: a request id, the route template (never the raw path or query), status and timing.
    The signed-in user and practice are added to the same line by the auth step. Bodies are never logged."""
    request_id = request.headers.get("x-request-id", "")[:64]
    if not re.fullmatch(r"[A-Za-z0-9_.-]{8,64}", request_id):
        request_id = uuid4().hex
    token = start_context(request_id=request_id)
    crisis_heard.set([])
    started = time.perf_counter()
    status = 500
    try:
        if is_cross_site_write(request):
            response: Response = JSONResponse({"detail": "This request did not come from Saarthi"}, status_code=403)
        else:
            response = await call_next(request)
        status = response.status_code
        response.headers["X-Request-ID"] = request_id
        return response
    except Exception:
        request_log.exception("unhandled error")
        reply = request_guard.crisis_reply()  # never "server error" to somebody who asked for help
        if reply is None:
            raise
        status = 200
        reply.headers["X-Request-ID"] = request_id
        return reply
    finally:
        route = getattr(request.scope.get("route"), "path", None) or "unmatched"
        request_log.info("request", extra={"method": request.method, "route": route, "status": status,
                                           "duration_ms": round((time.perf_counter() - started) * 1000, 1)})
        end_context(token)


request_guard.install(app)
app.include_router(accounts_router)
app.include_router(signin_router)
app.include_router(reach_router)
app.include_router(consents_router)
app.include_router(calls_router)
app.include_router(notetaker_router)
app.include_router(homework_router)
app.include_router(billing_router)
app.include_router(gateway_router)
app.include_router(packages_router)
app.include_router(move_in_router)
app.include_router(programmes_router)
app.include_router(launchpad_router)
app.include_router(matching_router)
app.include_router(session_checks_router)
app.include_router(care_record_router)
app.include_router(schedule_router)
app.include_router(groups_router)
app.include_router(groupcalls_router)
app.include_router(waitlist_router)
app.include_router(resources_router)
app.include_router(reviews_router)
app.include_router(messages_router)
app.include_router(notifications_router)
app.include_router(screening_router)
app.include_router(bookings_router)
app.include_router(intake_router)
app.include_router(erasure_router)
app.include_router(exercises_router)
app.include_router(braindump_router)
app.include_router(skills_router)
app.include_router(journeys_router)
app.include_router(analytics_router)
app.include_router(verification_router)
app.include_router(admin_queue_router)
app.include_router(front_desk_router)
app.include_router(google_calendar_router)
app.include_router(plans_router)
app.include_router(programme_billing_router)
app.include_router(audit_router)
app.include_router(practice_setup_router)
app.include_router(launch_router)
app.include_router(sites_router)
app.include_router(ask_router)
app.include_router(contact_router)
app.include_router(jobs_router)


def _create_publish_action(db: Session, practice: Practice, page: dict[str, object], run_id: str | None = None) -> PendingAction:
    action = PendingAction(
        practice_id=practice.id,
        type="publish_page",
        payload={"practice_id": practice.id, "draft": page, "run_id": run_id},
        status="pending",
        idempotency_key=uuid4().hex,
    )
    db.add(action)
    return action


def _notes_label(db: Session, user_id: int | None, at: datetime | None) -> str | None:
    if at is None:
        return None
    who = db.get(User, user_id) if user_id else None
    return f"AI-drafted, approved by {who.name if who else 'therapist'} on {at.date().isoformat()}"


def _next_plan(latest: CasePlan, action: PendingAction, now: datetime) -> dict[str, object]:
    """Fields of the case_plan version an apply_plan_update approval creates. The formulation is never touched:
    the approved AI draft goes to update_notes. Used by both preview and apply."""
    return {"approach": latest.approach, "goals_json": latest.goals_json, "formulation_text": latest.formulation_text,
            "update_notes": str(action.payload.get("update_text", "")),
            "update_notes_approved_by": action.assignee_user_id, "update_notes_approved_at": now}


def _plan_diff(db: Session, action: PendingAction) -> dict[str, object] | None:
    client_id = action.payload.get("client_id")
    if not isinstance(client_id, int) or action.assignee_user_id is None:
        return None
    latest = (db.query(CasePlan).filter(CasePlan.client_id == client_id, CasePlan.therapist_user_id == action.assignee_user_id)
              .order_by(CasePlan.version.desc()).first())
    if latest is None:
        return None
    nxt = _next_plan(latest, action, datetime.now(timezone.utc))
    snap = lambda approach, goals, text, notes, label: {  # noqa: E731
        "approach": approach, "goals": [str(g.get("text", "")) for g in goals], "formulation": text,
        "update_notes": notes, "update_notes_label": label}
    before = snap(latest.approach, latest.goals_json, latest.formulation_text, latest.update_notes,
                  _notes_label(db, latest.update_notes_approved_by, latest.update_notes_approved_at))
    after = snap(nxt["approach"], nxt["goals_json"], nxt["formulation_text"], nxt["update_notes"],
                 _notes_label(db, nxt["update_notes_approved_by"], nxt["update_notes_approved_at"]))
    return {"before": before, "after": after,
            "changed": [k for k in ("approach", "goals", "formulation", "update_notes") if before[k] != after[k]],
            "stale": latest.id != action.payload.get("base_plan_id")}


def _action_preview(db: Session, action: PendingAction) -> dict[str, object]:
    """Server-computed: who the action concerns and exactly what would reach the client on approval."""
    client_id = action.payload.get("client_id")
    client = db.query(User).filter(User.id == client_id).first() if isinstance(client_id, int) else None
    if action.type in ("release_exercise", "brain_dump"):
        draft = action.payload.get("draft")
        slug = draft.get("exercise") if action.type == "brain_dump" and isinstance(draft, dict) else action.payload.get("exercise")
        ex = db.query(Exercise).filter(Exercise.slug == slug).first()
        if ex is not None:
            title, template = template_for(ex)
            labels = [str(f.get("label", f.get("id", ""))) for f in (template.get("fields") or []) if isinstance(f, dict)]
            view = {"kind": "exercise", "title": title, "fields": labels,
                    "note": "Appears under \"Approved exercises\" on the client's dashboard. Nothing else is sent."}
            return {"client_name": client.name if client else None, "client_view": view}
    if action.type == "journey_draft":
        draft = action.payload.get("draft") if isinstance(action.payload.get("draft"), dict) else {}
        steps = draft.get("steps") or []
        return {"client_name": client.name if client else None,
                "client_view": {"kind": "journey", "title": draft.get("title_en"),
                                "fields": [f"Week {s.get('week')}: {s.get('text_en')}" for s in steps if isinstance(s, dict)],
                                "note": "Appears on the client's dashboard as a programme starting today. Nothing else is sent."}}
    if action.type == "brain_dump":
        return {"client_name": client.name if client else None,
                "client_view": {"kind": "nothing", "note": "Nothing reaches the client. Approving marks this note as reviewed."}}
    note = ("Nothing reaches the client. This adds a new version to your own case plan only."
            if action.type == "apply_plan_update" else "Nothing reaches the client. This is a private briefing for you.")
    out: dict[str, object] = {"client_name": client.name if client else None, "client_view": {"kind": "nothing", "note": note}}
    if action.type == "apply_plan_update":
        out["diff"] = _plan_diff(db, action)
    return out


def _pending_action_result(action: PendingAction) -> dict[str, object]:
    return {
        "id": action.id,
        "type": action.type,
        "status": action.status,
        "practice_id": action.practice_id,
        "idempotency_key": action.idempotency_key,
        "decided_by": action.decided_by,
        "decided_at": (action.decided_at.replace(tzinfo=timezone.utc).isoformat() if action.decided_at else None),  # naive column stores UTC
    }


OWNER_ACTION_TYPES = {"publish_page", "launch_plan"}
THERAPIST_ACTION_TYPES = {"copilot_briefing", "release_exercise", "apply_plan_update", "brain_dump", "journey_draft"}


def _get_owner_pending_action(db: Session, action_id: int, user: User) -> PendingAction:
    action = db.query(PendingAction).filter(PendingAction.id == action_id).with_for_update().first()
    if action is None:
        raise HTTPException(status_code=404, detail="Pending action not found")
    if action.type in THERAPIST_ACTION_TYPES:
        if user.role != UserRole.therapist or action.assignee_user_id != user.id:
            raise HTTPException(status_code=403, detail="Access denied")
        return action
    practice = db.query(Practice).filter(Practice.id == action.practice_id).first()
    if action.type not in OWNER_ACTION_TYPES or user.role != UserRole.practice_owner or practice is None or practice.owner_id != user.id:
        raise HTTPException(status_code=403, detail="Access denied")
    return action


def _decide_briefing(db: Session, action: PendingAction, user: User, decision: str) -> None:
    """Therapist decision on a copilot briefing. Marks the draft only; nothing is sent to the client."""
    briefing = db.query(CopilotBriefing).filter(CopilotBriefing.id == action.payload.get("briefing_id"),
                                                CopilotBriefing.therapist_user_id == user.id).first()
    if briefing is None:
        raise HTTPException(status_code=409, detail="Briefing draft is unavailable")
    briefing.status = decision
    action.status = decision
    action.decided_by = user.id
    action.decided_at = datetime.now(timezone.utc)


def _release_exercise(db: Session, action: PendingAction, user: User, slug: object = None) -> None:
    """Therapist approval creates the assignment. action.status gates replays, pending_action_id is unique."""
    client_id = action.payload.get("client_id")
    exercise = db.query(Exercise).filter(Exercise.slug == (slug or action.payload.get("exercise"))).first()
    if exercise is None or not isinstance(client_id, int) or not therapist_has_client(db, user.id, client_id):
        raise HTTPException(status_code=409, detail="Exercise release is unavailable")
    db.execute(select(User.id).where(User.id == client_id).with_for_update())  # two approvals at once
    already = db.scalar(select(Assignment.id).where(Assignment.client_id == client_id, Assignment.therapist_user_id == user.id,
                                                    Assignment.exercise_id == exercise.id, Assignment.status == "assigned").limit(1))
    if already is None:  # the same exercise is not given twice while the first is still open
        notify_user(db, client_id, "homework", "/client")
        db.add(Assignment(client_id=client_id, therapist_user_id=user.id, exercise_id=exercise.id,
                          pending_action_id=action.id, status="assigned"))
    action.status = "approved"
    action.decided_by = user.id
    action.decided_at = datetime.now(timezone.utc)


def _approve_brain_dump(db: Session, action: PendingAction, user: User) -> None:
    """Approval releases the draft's exercise through the normal release path; a note with no exercise is just reviewed."""
    draft = action.payload.get("draft")
    slug = draft.get("exercise") if isinstance(draft, dict) else None
    if slug:
        _release_exercise(db, action, user, slug)
        return
    if not therapist_has_client(db, user.id, action.payload.get("client_id", -1)):
        raise HTTPException(status_code=409, detail="This note is unavailable")
    action.status = "approved"
    action.decided_by = user.id
    action.decided_at = datetime.now(timezone.utc)


def _apply_plan_update(db: Session, action: PendingAction, user: User) -> None:
    """Therapist approval creates a new case_plan version. Refuses if the plan changed since the draft."""
    client_id = action.payload.get("client_id")
    if not isinstance(client_id, int) or not therapist_has_client(db, user.id, client_id):
        raise HTTPException(status_code=409, detail="Plan update is unavailable")
    latest = (db.query(CasePlan).filter(CasePlan.client_id == client_id, CasePlan.therapist_user_id == user.id)
              .order_by(CasePlan.version.desc()).with_for_update().first())
    if latest is None or latest.id != action.payload.get("base_plan_id"):
        raise HTTPException(status_code=409, detail="The plan changed since this draft; reject it and re-run the check")
    now = datetime.now(timezone.utc)
    db.add(CasePlan(client_id=client_id, therapist_user_id=user.id, version=latest.version + 1, approved_at=now,
                    **_next_plan(latest, action, now)))
    action.status = "approved"
    action.decided_by = user.id
    action.decided_at = now


def _check_action_key(action: PendingAction, idempotency_key: str | None) -> None:
    if not idempotency_key:
        raise HTTPException(status_code=422, detail="An Idempotency-Key header is required")
    if idempotency_key != action.idempotency_key:
        raise HTTPException(status_code=409, detail="A matching Idempotency-Key header is required")


def _build_practice_page(payload: PracticeDraft) -> dict[str, object]:
    specialty_text = ", ".join(payload.specialties) if payload.specialties else "wellbeing"
    tone = payload.tone or "warm and calm"
    if payload.tagline:
        tagline = payload.tagline
    else:
        tagline = f"Compassionate support for {specialty_text} in {payload.location}."
    return {
        "tagline": tagline,
        "about": (
            f"{payload.name} offers a warm, grounded approach to support people navigating "
            f"{specialty_text} with {tone.lower()} care."
        ),
        "services": [
            {"title": "Initial consultation", "description": "A first conversation to understand your needs and goals."},
            {"title": "Supportive sessions", "description": f"Gentle, structured support informed by {', '.join(payload.approaches) or 'evidence-based practice'}."},
        ],
        "faq": [
            {"question": "What do sessions look like?", "answer": "Sessions are collaborative, practical, and paced to fit your needs."},
            {"question": "Is this online or in-person?", "answer": f"This practice offers {payload.session_type} sessions."},
        ],
        "what_to_expect": [
            "Clear goals and a collaborative plan",
            "A respectful, trauma-informed approach",
            "Simple next steps between sessions",
        ],
        "location": payload.location,
        "languages": payload.languages,
        "specialties": payload.specialties,
        "approaches": payload.approaches,
        "fee_range": payload.fee_range,
        "session_type": payload.session_type,
    }


@app.get("/")
def root() -> dict[str, str]:
    return {"status": "ok", "message": "Hello from Caddy"}


@app.get("/health")
def health(response: Response) -> dict[str, str]:
    """503 when the database cannot be used, so a deploy or an uptime check never calls a dead site healthy."""
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        db_status = "connected"
    except Exception:
        db_status = "unavailable"
    # Redis is optional for liveness: an outage degrades limits and queues but must not take the API out of rotation.
    if db_status != "connected":
        response.status_code = 503
    return {"status": "ok" if db_status == "connected" else "unavailable", "db": db_status, "redis": redis_status()}


@app.post("/practices/draft", response_model=PracticeDraftOut)
def draft_practice(
    payload: PracticeDraft,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(UserRole.practice_owner, UserRole.admin)),
) -> dict[str, object]:
    combined_text = " ".join(
        [
            payload.name,
            payload.location,
            " ".join(payload.languages),
            " ".join(payload.specialties),
            " ".join(payload.approaches),
            payload.fee_range,
            payload.tone,
            payload.session_type,
        ]
    )
    if not check_claims(combined_text):
        raise HTTPException(status_code=422, detail="Claims check failed: promotional language is not allowed.")

    page = _build_practice_page(payload)
    practice = Practice(
        name=payload.name,
        slug=_generate_unique_slug(db, payload.name),
        owner_id=current_user.id,
        status="draft",
        verified=False,
        page_json=json.dumps(page),
    )
    db.add(practice)
    db.flush()
    action = _create_publish_action(db, practice, page)
    db.commit()
    db.refresh(practice)
    return {"id": practice.id, "status": practice.status, "slug": practice.slug, "page": page, "pending_action": _pending_action_result(action)}


@app.get("/practices", response_model=PracticesOut)
def list_practices(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict[str, object]:
    if current_user.role == UserRole.admin:
        records = db.query(Practice).all()
    elif current_user.role == UserRole.practice_owner:
        records = db.query(Practice).filter(Practice.owner_id == current_user.id).all()
    else:
        raise HTTPException(status_code=403, detail="Access denied")

    items = []
    for record in records:
        page = json.loads(record.page_json or "{}")
        items.append({
            "id": record.id,
            "name": record.name,
            "slug": record.slug,
            "status": record.status,
            "verified": record.verified,
            "page": page,
        })
    return {"items": items}


@app.get("/practices/public", response_model=PublicPracticesOut)
def public_practices(
    db: Session = Depends(get_db),
    language: str | None = Query(default=None),
    specialty: str | None = Query(default=None),
    approach: str | None = Query(default=None),
    fee_max: int | None = Query(default=None),
    session_type: str | None = Query(default=None),
    city: str | None = Query(default=None),
    specialisation: str | None = Query(default=None),
) -> dict[str, object]:
    specialty = specialty or specialisation
    records = db.query(Practice).filter(Practice.status == "published", Practice.verified.is_(True)).all()
    items = []
    for record in records:
        page = json.loads(record.page_json or "{}")
        fee = page.get("fee_range")
        fee_value = None
        if isinstance(fee, str):
            parts = [part for part in re.findall(r"\d+", fee) if part]
            fee_value = int(parts[-1]) if parts else None
        if language and language.lower() not in {entry.lower() for entry in page.get("languages", [])}:
            continue
        if specialty and specialty.lower() not in {entry.lower() for entry in page.get("specialties", [])}:
            continue
        if approach and approach.lower() not in {entry.lower() for entry in page.get("approaches", [])}:
            continue
        if city and city.strip().lower() not in str(page.get("location", "")).lower():
            continue
        if fee_max is not None and fee_value is not None and fee_value > fee_max:
            continue
        if session_type and str(page.get("session_type", "")).lower() != session_type.lower():
            continue
        items.append({
            "id": record.id,
            "name": record.name,
            "slug": record.slug,
            "status": record.status,
            "verified": record.verified,
            "page": page,
        })
    return {"items": items, "total": len(items)}


@app.get("/p/{slug}", response_model=PublicPracticeDetailOut)
def public_practice_detail(slug: str, db: Session = Depends(get_db)) -> dict[str, object]:
    record = db.query(Practice).filter(Practice.slug == slug, Practice.status == "published", Practice.verified.is_(True)).first()
    if not record:
        raise HTTPException(status_code=404, detail="Practice not found")
    page = json.loads(record.page_json or "{}")
    payload = {"practice": {"id": record.id, "name": record.name, "slug": record.slug, "verified": record.verified, "page": page}}
    return payload


@app.post("/therapists/me/profile")
def save_therapist_profile(
    payload: TherapistProfileIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(UserRole.therapist)),
) -> dict[str, object]:
    # Practice membership is never set here: it comes only from accepting an invitation (or the seed).
    profile = ensure_profile(db, current_user)
    if profile.left_practice_at is not None:
        raise HTTPException(status_code=409, detail="You were removed from your practice. Ask a practice to invite you.")
    profile.bio = payload.bio
    profile.approaches = payload.approaches
    profile.languages = payload.languages
    profile.fee = payload.fee
    db.commit()
    db.refresh(profile)
    return profile_dict(profile, _practice_name(db, profile))


@app.get("/therapists/me/profile", response_model=TherapistProfileOut)
def get_therapist_profile(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(UserRole.therapist)),
) -> dict[str, object]:
    profile = ensure_profile(db, current_user)
    db.commit()
    return profile_dict(profile, _practice_name(db, profile))


@app.get("/therapists/public", response_model=PublicTherapistsOut)
def public_therapists(
    practice_id: int | None = Query(default=None),
    city: str | None = Query(default=None),
    language: str | None = Query(default=None),
    specialisation: str | None = Query(default=None),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    query = public_therapist_query(db)
    if practice_id is not None:
        query = query.filter(TherapistProfile.practice_id == practice_id)
    rows = query.order_by(TherapistProfile.id.asc()).all()
    items = []
    for profile, user, practice in rows:
        if language and language.lower() not in {x.lower() for x in profile.languages or []}:
            continue
        if specialisation and specialisation.lower() not in {x.lower() for x in profile.specialisations or []}:
            continue
        if city and city.strip().lower() not in str(json.loads(practice.page_json or "{}").get("location", "")).lower():
            continue
        items.append(therapist_payload(profile, user, practice))
    return {"items": items}


@app.get("/therapists/public/{therapist_id}", response_model=PublicTherapist)
def public_therapist(therapist_id: int, db: Session = Depends(get_db)) -> dict[str, object]:
    row = public_therapist_query(db, therapist_id).first()
    if row is None:
        raise HTTPException(status_code=404, detail="Therapist not found")
    return therapist_payload(*row)


@app.get("/admin/therapists", response_model=AdminTherapistsOut)
def admin_therapists(
    db: Session = Depends(get_db),
    _: User = Depends(require_roles(UserRole.admin)),
) -> dict[str, object]:
    rows = (db.query(TherapistProfile, User, Practice).join(User, User.id == TherapistProfile.user_id)
            .outerjoin(Practice, Practice.id == TherapistProfile.practice_id).order_by(TherapistProfile.id).all())
    return {"items": [{"id": p.id, "name": u.name, "practice_id": pr.id if pr else None, "practice_name": pr.name if pr else None, "verified": p.verified,
                       "verification_status": p.verification_status}
                      for p, u, pr in rows]}


@app.get("/pending-actions", response_model=OwnerActionsOut)
def list_pending_actions(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict[str, object]:
    if current_user.role != UserRole.practice_owner:
        raise HTTPException(status_code=403, detail="Access denied")
    rows = (
        db.query(PendingAction)
        .join(Practice, Practice.id == PendingAction.practice_id)
        .filter(Practice.owner_id == current_user.id, PendingAction.type.in_(OWNER_ACTION_TYPES))
        .order_by(PendingAction.created_at.desc(), PendingAction.id.desc())
        .all()
    )
    return {"items": [_pending_action_result(row) | {"payload": row.payload} for row in rows]}


@app.post("/pending-actions/{action_id}/approve", response_model=PendingActionOut)
def approve_pending_action(
    action_id: int,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict[str, object]:
    action = _get_owner_pending_action(db, action_id, current_user)
    if action.status == "pending" and action.type == "copilot_briefing":
        _check_action_key(action, idempotency_key)
        _decide_briefing(db, action, current_user, "approved")
        replay = False
    elif action.status == "pending" and action.type == "release_exercise":
        _check_action_key(action, idempotency_key)
        _release_exercise(db, action, current_user)
        replay = False
    elif action.status == "pending" and action.type == "apply_plan_update":
        _check_action_key(action, idempotency_key)
        _apply_plan_update(db, action, current_user)
        replay = False
    elif action.status == "pending" and action.type == "brain_dump":
        _check_action_key(action, idempotency_key)
        _approve_brain_dump(db, action, current_user)
        replay = False
    elif action.status == "pending" and action.type == "journey_draft":
        _check_action_key(action, idempotency_key)
        approve_journey_draft(db, action, current_user)
        replay = False
    elif action.status == "pending" and action.type == "launch_plan":
        _check_action_key(action, idempotency_key)
        apply_launch_plan(db, action, current_user)
        replay = False
    elif action.status == "pending":
        _check_action_key(action, idempotency_key)
        if action.type != "publish_page":
            raise HTTPException(status_code=422, detail="Unsupported pending action type")
        practice = db.query(Practice).filter(Practice.id == action.practice_id).first()
        draft = action.payload.get("draft")
        if practice is None or not isinstance(draft, dict):
            raise HTTPException(status_code=409, detail="Pending action draft is unavailable")
        practice.page_json = json.dumps(draft)
        if practice.verification_status == "verified":  # an unverified practice stays a draft until an admin verifies it
            practice.status = "published"
        action.status = "approved"
        action.decided_by = current_user.id
        action.decided_at = datetime.now(timezone.utc)
        replay = False
    else:
        replay = True

    db.add(AuditLog(
        action="pending_action.approve",
        actor_id=current_user.id,
        entity_type="pending_action",
        entity_id=action.id,
        details={"result_status": action.status, "idempotent_replay": replay},
    ))
    db.commit()
    return _pending_action_result(action)


@app.put("/pending-actions/{action_id}/draft", response_model=PendingActionOut)
def edit_brain_dump_draft(
    action_id: int,
    payload: DraftEdit,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict[str, object]:
    """Therapist edits a pending brain-dump draft before deciding. Nothing is released until approval."""
    action = _get_owner_pending_action(db, action_id, current_user)
    if action.type != "brain_dump" or action.status != "pending":
        raise HTTPException(status_code=409, detail="This draft cannot be edited")
    if payload.exercise and db.query(Exercise).filter(Exercise.slug == payload.exercise).first() is None:
        raise HTTPException(status_code=422, detail="Unknown exercise")
    violations = clinical_output_violations(" ".join([*payload.themes, *payload.mood_tags, payload.summary]))
    if violations:
        raise HTTPException(status_code=422, detail="Drafts cannot contain diagnoses or medication advice")
    action.payload = action.payload | {"draft": payload.model_dump()}
    db.add(AuditLog(action="pending_action.edit", actor_id=current_user.id, entity_type="pending_action",
                    entity_id=action.id, details={}))
    db.commit()
    return _pending_action_result(action)


@app.post("/pending-actions/{action_id}/reject", response_model=PendingActionOut)
def reject_pending_action(
    action_id: int,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict[str, object]:
    action = _get_owner_pending_action(db, action_id, current_user)
    if action.status == "pending":
        _check_action_key(action, idempotency_key)
        if action.type == "copilot_briefing":
            _decide_briefing(db, action, current_user, "rejected")
        action.status = "rejected"
        action.decided_by = current_user.id
        action.decided_at = datetime.now(timezone.utc)
        replay = False
    else:
        replay = True

    db.add(AuditLog(
        action="pending_action.reject",
        actor_id=current_user.id,
        entity_type="pending_action",
        entity_id=action.id,
        details={"result_status": action.status, "idempotent_replay": replay},
    ))
    db.commit()
    return _pending_action_result(action)


@app.post("/practices/{practice_id}/draft-with-agent", response_model=PracticeDraftOut)
def draft_practice_with_agent(
    practice_id: int,
    payload: dict[str, object],
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict[str, object]:
    practice = db.query(Practice).filter(Practice.id == practice_id).first()
    if not practice:
        raise HTTPException(status_code=404, detail="Practice not found")
    if practice.owner_id != current_user.id and current_user.role != UserRole.admin:
        raise HTTPException(status_code=403, detail="Access denied")

    launch_input = {
        "name": str(payload.get("name", practice.name)),
        "location": str(payload.get("location", "Bengaluru")),
        "languages": payload.get("languages", []) or [],
        "specialties": payload.get("specialties", []) or [],
        "approaches": payload.get("approaches", []) or [],
        "fee_range": str(payload.get("fee_range", "2000-3000")),
        "tone": str(payload.get("tone", "warm and calm")),
        "session_type": str(payload.get("session_type", "online")),
    }
    try:
        with llm_scope(practice_id=practice.id, user_id=current_user.id, agent="launch"):
            result = run_launch_agent(launch_input)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    # The draft lives only in the pending action. page_json is what the public page serves, so it changes on approval.
    for run in result.get("agent_runs", []):
        db.add(AgentRun(practice_id=practice.id, run_id=str(run["run_id"]), step=int(run["step"]), tool=str(run["tool"]), summary=str(run["summary"])))
    action = _create_publish_action(db, practice, result["page"], str(result.get("run_id", "")))
    db.commit()
    db.refresh(practice)

    return {"id": practice.id, "status": practice.status, "slug": practice.slug, "page": result["page"], "run_id": result.get("run_id"), "pending_action": _pending_action_result(action)}


@app.get("/practices/{practice_id}/agent-runs", response_model=AgentRunsOut)
def practice_agent_runs(
    practice_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict[str, object]:
    practice = db.query(Practice).filter(Practice.id == practice_id).first()
    if not practice:
        raise HTTPException(status_code=404, detail="Practice not found")
    if practice.owner_id != current_user.id and current_user.role != UserRole.admin:
        raise HTTPException(status_code=403, detail="Access denied")

    rows = db.query(AgentRun).filter(AgentRun.practice_id == practice_id, AgentRun.agent == "launch").order_by(AgentRun.step.asc()).all()
    return {"items": [{"run_id": row.run_id, "step": row.step, "tool": row.tool, "summary": row.summary, "created_at": row.created_at.isoformat()} for row in rows]}


# ---------- 4b: session notes, assessments, case plans, copilot (therapist of the client only) ----------

@app.put("/bookings/{booking_id}/session-notes", response_model=SessionNotesOut)
def save_session_notes(
    booking_id: int,
    payload: SessionNotesIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict[str, object]:
    booking, profile = therapist_booking(db, booking_id, current_user)
    return save_notes(db, booking, profile, current_user, payload.raw_notes, payload.source)


@app.get("/bookings/{booking_id}/session-notes", response_model=SessionNotesOut)
def get_session_notes(
    booking_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict[str, object]:
    booking, _ = therapist_booking(db, booking_id, current_user)
    row = db.query(TherapySession).filter(TherapySession.booking_id == booking.id).first()
    if row is None:
        raise HTTPException(status_code=404, detail="Session notes not found")
    return session_payload(row)


@app.post("/clients/{client_id}/assessments", response_model=AssessmentOut)
def record_assessment(
    client_id: int,
    payload: AssessmentIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_therapist_of_client),
) -> dict[str, object]:
    try:
        total = assessment_total(payload.type, payload.item_scores)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    row = Assessment(client_id=client_id, recorded_by=current_user.id, type=payload.type,
                     item_scores=payload.item_scores, total=total,
                     taken_at=payload.taken_at or datetime.now(timezone.utc))
    db.add(row)
    db.flush()
    flagged = phq9_item9_positive(payload.type, payload.item_scores)
    if flagged:
        raise_risk_alert(db, therapist_user_id=current_user.id, client_id=client_id,
                         source="phq9_item9", source_id=row.id, match="PHQ-9 item 9 > 0")
    db.commit()
    return {"id": row.id, "type": row.type, "total": row.total, "item_scores": row.item_scores,
            "taken_at": row.taken_at.isoformat(), "risk_alert": flagged}


@app.get("/clients/{client_id}/assessments", response_model=AssessmentsOut)
def list_assessments(
    client_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_therapist_of_client),
) -> dict[str, object]:
    rows = db.query(Assessment).filter(Assessment.client_id == client_id).order_by(Assessment.taken_at.asc()).all()
    return {"items": [{"id": r.id, "type": r.type, "total": r.total, "item_scores": r.item_scores,
                       "taken_at": r.taken_at.isoformat()} for r in rows]}


def _plan_payload(db: Session, row: CasePlan) -> dict[str, object]:
    return {"id": row.id, "client_id": row.client_id, "version": row.version, "approach": row.approach,
            "formulation_text": row.formulation_text, "goals": row.goals_json,
            "approved_at": row.approved_at.isoformat() if row.approved_at else None,
            "created_at": row.created_at.isoformat(), "update_notes": row.update_notes,
            "update_notes_label": _notes_label(db, row.update_notes_approved_by, row.update_notes_approved_at)}


@app.post("/clients/{client_id}/case-plans", response_model=CasePlanOut)
def create_case_plan_version(
    client_id: int,
    payload: CasePlanIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_therapist_of_client),
) -> dict[str, object]:
    """Formulation is written by the therapist; each save is a new immutable version."""
    latest = (db.query(CasePlan).filter(CasePlan.client_id == client_id, CasePlan.therapist_user_id == current_user.id)
              .order_by(CasePlan.version.desc()).with_for_update().first())
    row = CasePlan(client_id=client_id, therapist_user_id=current_user.id, version=(latest.version + 1) if latest else 1,
                   approach=payload.approach, formulation_text=payload.formulation_text,
                   goals_json=[g.model_dump() for g in payload.goals],
                   approved_at=datetime.now(timezone.utc) if payload.approve else None,
                   **({"update_notes": latest.update_notes, "update_notes_approved_by": latest.update_notes_approved_by,
                       "update_notes_approved_at": latest.update_notes_approved_at} if latest else {}))
    db.add(row)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="Case plan version conflict; retry") from exc
    return _plan_payload(db, row)


@app.post("/clients/{client_id}/case-plans/{plan_id}/approve", response_model=CasePlanOut)
def approve_case_plan(
    client_id: int,
    plan_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_therapist_of_client),
) -> dict[str, object]:
    row = db.query(CasePlan).filter(CasePlan.id == plan_id, CasePlan.client_id == client_id,
                                    CasePlan.therapist_user_id == current_user.id).first()
    if row is None:
        raise HTTPException(status_code=404, detail="Case plan not found")
    if row.approved_at is None:
        row.approved_at = datetime.now(timezone.utc)
        db.commit()
    return _plan_payload(db, row)


@app.get("/clients/{client_id}/case-plans", response_model=CasePlansOut)
def list_case_plans(
    client_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_therapist_of_client),
) -> dict[str, object]:
    rows = (db.query(CasePlan).filter(CasePlan.client_id == client_id, CasePlan.therapist_user_id == current_user.id)
            .order_by(CasePlan.version.desc()).all())
    return {"items": [_plan_payload(db, r) for r in rows]}


@app.post("/therapists/me/prepare-my-day", response_model=PrepareDayOut)
def prepare_my_day_endpoint(
    hours: int = Query(default=24, ge=1, le=168),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(UserRole.therapist)),
) -> dict[str, object]:
    try:
        return {"items": prepare_my_day(db, current_user, hours=hours)}
    except CopilotError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post("/therapist/overnight-check", response_model=OvernightOut)
def overnight_check(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(UserRole.therapist)),
) -> dict[str, object]:
    try:
        return run_overnight_check(db, current_user)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.get("/therapist/overnight-status", response_model=OvernightStatusOut)
def overnight_status_view(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(UserRole.therapist)),
) -> dict[str, object]:
    try:
        return overnight_status(db, current_user)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.get("/therapists/me/briefings", response_model=BriefingsOut)
def list_briefings(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(UserRole.therapist)),
) -> dict[str, object]:
    rows = (db.query(CopilotBriefing).filter(CopilotBriefing.therapist_user_id == current_user.id)
            .order_by(CopilotBriefing.created_at.desc()).limit(50).all())
    return {"items": [{"id": r.id, "client_id": r.client_id, "status": r.status, "run_id": r.run_id,
                       "briefing": r.briefing_json, "created_at": r.created_at.isoformat()} for r in rows]}


@app.get("/therapists/me/pending-actions", response_model=TherapistActionsOut)
def therapist_pending_actions(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(UserRole.therapist)),
) -> dict[str, object]:
    rows = (db.query(PendingAction).filter(PendingAction.assignee_user_id == current_user.id,
                                           PendingAction.type.in_(THERAPIST_ACTION_TYPES))
            .order_by(PendingAction.created_at.desc()).all())
    return {"items": [_pending_action_result(r) | {"payload": r.payload} | _action_preview(db, r) for r in rows]}


@app.get("/therapists/me/alerts", response_model=AlertsOut)
def therapist_alerts(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(UserRole.therapist)),
) -> dict[str, object]:
    rows = (db.query(Alert).filter(Alert.therapist_user_id == current_user.id)
            .order_by(Alert.acknowledged.asc(), Alert.created_at.desc()).all())
    with system_privileges(db):  # an alert can arrive before the client has a booking the therapist can read
        names = dict(db.execute(select(User.id, User.name).where(User.id.in_({r.client_id for r in rows}))).all())
    return {"items": [{"id": r.id, "client_id": r.client_id, "client_name": names.get(r.client_id), "type": r.type, "priority": r.priority,
                       "payload": r.payload, "acknowledged": r.acknowledged,
                       "acknowledged_at": r.acknowledged_at.isoformat() if r.acknowledged_at else None,
                       "created_at": r.created_at.isoformat()}
                      for r in rows]}


@app.post("/alerts/{alert_id}/acknowledge", response_model=AlertItem)
def acknowledge_alert(
    alert_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(UserRole.therapist)),
) -> dict[str, object]:
    alert = db.query(Alert).filter(Alert.id == alert_id).with_for_update().first()
    if alert is None:
        raise HTTPException(status_code=404, detail="Alert not found")
    if alert.therapist_user_id != current_user.id:
        raise HTTPException(status_code=403, detail="Access denied")
    replay = alert.acknowledged
    if not replay:
        alert.acknowledged = True
        alert.acknowledged_at = datetime.now(timezone.utc)
        if alert.type == "risk":
            alert.dedupe_key = None  # the same words again must alert again
    db.add(AuditLog(action="alert.acknowledge", actor_id=current_user.id, entity_type="alert", entity_id=alert.id,
                    details={"type": alert.type, "idempotent_replay": replay}))
    db.commit()
    return {"id": alert.id, "client_id": alert.client_id, "type": alert.type, "priority": alert.priority,
            "payload": alert.payload, "acknowledged": alert.acknowledged,
            "acknowledged_at": alert.acknowledged_at.isoformat() if alert.acknowledged_at else None,
            "created_at": alert.created_at.isoformat()}


@app.get("/therapists/me/agent-runs", response_model=AgentRunsOut)
def therapist_agent_runs(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(UserRole.therapist)),
) -> dict[str, object]:
    rows = (db.query(AgentRun).filter(AgentRun.actor_user_id == current_user.id,
                                         AgentRun.agent.in_(("copilot", "monitor", "ask")))
            .order_by(AgentRun.created_at.desc(), AgentRun.step.asc()).limit(200).all())
    return {"items": [{"run_id": r.run_id, "step": r.step, "tool": r.tool, "summary": r.summary,
                       "created_at": r.created_at.isoformat()} for r in rows]}
