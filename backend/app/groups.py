"""Group sessions: a therapist opens a group with a fixed list of meetings, clients join and pay once, and an online group meets
in its own video room. Members see each other's chosen names and nothing else. Being in a group does not open a client's records
to the therapist: that still needs a session or a case plan of their own."""
from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import Field, model_validator
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from backend.app import outbox
from backend.app.auth import require_roles
from backend.app.billing import IST, _paise, _profile, create_invoice
from backend.app.bookings import public_therapist_query, slot_is_taken
from backend.app.clinical import current_therapists, raise_risk_alert, scan_client_text
from backend.app.db import get_db, system_privileges
from backend.app.models import AuditLog, AvailabilitySlot, Group, GroupMeeting, GroupMember, Invoice, TherapistProfile, User, UserRole
from backend.app.notifications import notify_user
from backend.app.ratelimit import client_rate_limit
from backend.app.safety import check_claims, crisis_message
from backend.app.schemas import BaseModel
from backend.app.session_reminders import SOURCES, Appointment

router = APIRouter(tags=["groups"])
therapist_only, client_only = require_roles(UserRole.therapist), require_roles(UserRole.client)
ONLINE_LIMIT = 7  # and the therapist: every browser sends its picture to every other one, so more would not run on a phone


class GroupIn(BaseModel):
    title: str = Field(min_length=3, max_length=100)
    description: str = Field(min_length=10, max_length=1000)
    language: str = Field(pattern="^(en|hi)$")
    place: str | None = Field(default=None, min_length=3, max_length=200)
    capacity: int = Field(ge=2, le=30)
    fee: Decimal = Field(ge=0, le=200_000, decimal_places=2)  # rupees for the whole group, before tax
    first_meeting: datetime
    length_minutes: int = Field(default=60, ge=30, le=180)
    meetings: int = Field(default=6, ge=1, le=26)  # weekly

    @model_validator(mode="after")
    def _sane(self) -> GroupIn:
        if self.first_meeting.tzinfo is None:
            raise ValueError("The first meeting needs a timezone")
        if self.first_meeting <= datetime.now(timezone.utc):
            raise ValueError("The first meeting must be in the future")
        if self.first_meeting > datetime.now(timezone.utc) + timedelta(days=366):
            raise ValueError("The first meeting must be within a year")
        if self.place is None and self.capacity > ONLINE_LIMIT:
            raise ValueError(f"An online group can have at most {ONLINE_LIMIT} members")
        return self


class MeetingOut(BaseModel):
    id: int
    starts_at: datetime
    ends_at: datetime
    cancelled: bool


class GroupOut(BaseModel):
    id: int
    title: str
    description: str
    language: str
    place: str | None
    capacity: int
    fee: int  # paise, before tax
    open: bool
    therapist: str
    therapist_id: int
    spots_left: int
    meetings: list[MeetingOut]


class GroupsOut(BaseModel):
    items: list[GroupOut]


class MyGroup(BaseModel):
    group: GroupOut
    shown_name: str
    invoice_id: int | None
    invoice_status: str | None
    can_leave: bool


class MyGroupsOut(BaseModel):
    items: list[MyGroup]


class MemberOut(BaseModel):
    id: int
    name: str
    shown_name: str
    paid: str | None  # the invoice's status
    joined_at: datetime


class RosterOut(BaseModel):
    group: GroupOut
    members: list[MemberOut]


class JoinIn(BaseModel):
    shown_name: str = Field(min_length=1, max_length=30)
    agree: bool  # to keep what is said in the group private


class JoinOut(BaseModel):
    status: str  # joined | crisis
    message: str | None = None
    invoice_id: int | None = None


class OpenIn(BaseModel):
    open: bool


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _present(db: Session, rows: list[Group]) -> list[GroupOut]:
    ids = [g.id for g in rows]
    with system_privileges(db):  # counts and the therapist's name; who the members are never leaves here
        taken = {g: n for g, n in db.execute(select(GroupMember.group_id, func.count(GroupMember.id)).where(GroupMember.group_id.in_(ids), GroupMember.status == "joined").group_by(GroupMember.group_id))}
        meetings: dict[int, list[MeetingOut]] = {i: [] for i in ids}
        for m in db.scalars(select(GroupMeeting).where(GroupMeeting.group_id.in_(ids)).order_by(GroupMeeting.starts_at)):
            meetings[m.group_id].append(MeetingOut(id=m.id, starts_at=m.starts_at, ends_at=m.ends_at, cancelled=m.cancelled_at is not None))
        people = {u: (name or "", p) for u, name, p in db.execute(select(User.id, User.name, TherapistProfile.id).join(TherapistProfile, TherapistProfile.user_id == User.id)
                                                                  .where(User.id.in_({g.therapist_user_id for g in rows})))}
    return [GroupOut(id=g.id, title=g.title, description=g.description, language=g.language, place=g.place, capacity=g.capacity, fee=g.fee, open=g.open,
                     therapist=people[g.therapist_user_id][0], therapist_id=people[g.therapist_user_id][1], spots_left=max(0, g.capacity - taken.get(g.id, 0)), meetings=meetings[g.id]) for g in rows]


def _next_meeting(db: Session, group_id: int, now: datetime) -> bool:
    return db.scalar(select(GroupMeeting.id).where(GroupMeeting.group_id == group_id, GroupMeeting.cancelled_at.is_(None), GroupMeeting.starts_at > now).limit(1)) is not None


def busy_with_groups(db: Session, therapist_user_id: int) -> list[tuple[datetime, datetime]]:
    return [(a, b) for a, b in db.execute(select(GroupMeeting.starts_at, GroupMeeting.ends_at).where(
        GroupMeeting.therapist_user_id == therapist_user_id, GroupMeeting.cancelled_at.is_(None), GroupMeeting.ends_at > _now()))]


# ---------- therapist ----------

def _own(db: Session, group_id: int, user: User) -> Group:
    row = db.scalar(select(Group).where(Group.id == group_id, Group.therapist_user_id == user.id).with_for_update())
    if row is None:
        raise HTTPException(status_code=404, detail="Group not found")
    return row


@router.get("/therapists/me/groups", response_model=GroupsOut)
def my_groups(db: Session = Depends(get_db), user: User = Depends(therapist_only)) -> GroupsOut:
    return GroupsOut(items=_present(db, list(db.scalars(select(Group).where(Group.therapist_user_id == user.id).order_by(Group.id.desc())))))


@router.post("/therapists/me/groups", response_model=GroupOut)
def open_group(payload: GroupIn, db: Session = Depends(get_db), user: User = Depends(therapist_only)) -> GroupOut:
    if not check_claims(f"{payload.title}\n{payload.description}"):
        raise HTTPException(status_code=422, detail="Please do not promise a cure or guaranteed results")
    profile = _profile(db, user)
    db.execute(select(TherapistProfile.id).where(TherapistProfile.id == profile.id).with_for_update())  # one change to a calendar at a time
    length = timedelta(minutes=payload.length_minutes)
    times = [(payload.first_meeting + timedelta(weeks=i), payload.first_meeting + timedelta(weeks=i) + length) for i in range(payload.meetings)]
    if any(s < end and e > start for s, e in busy_with_groups(db, user.id) for start, end in times):
        raise HTTPException(status_code=409, detail="This overlaps another group you run")
    for start, end in times:
        inside = (AvailabilitySlot.therapist_id == profile.id, AvailabilitySlot.withdrawn_at.is_(None), AvailabilitySlot.starts_at < end, AvailabilitySlot.ends_at > start)
        db.execute(select(AvailabilitySlot.id).where(*inside).with_for_update())  # a client may be booking one of these now
        if db.scalar(select(AvailabilitySlot.id).where(*inside, slot_is_taken()).limit(1)) is not None:
            raise HTTPException(status_code=409, detail=f"You have a booked session at the time of the meeting on {start.astimezone(IST):%d %b}. Move it first.")
        db.execute(update(AvailabilitySlot).where(*inside).values(withdrawn_at=_now()), execution_options={"synchronize_session": False})  # no longer free for one-to-one sessions
    group = Group(therapist_user_id=user.id, title=payload.title.strip(), description=payload.description.strip(), language=payload.language, place=payload.place, capacity=payload.capacity,
                  fee=_paise(payload.fee), open=True)
    db.add(group)
    db.flush()
    db.add_all(GroupMeeting(group_id=group.id, therapist_user_id=user.id, starts_at=a, ends_at=b) for a, b in times)
    db.commit()
    return _present(db, [group])[0]


@router.get("/therapists/me/groups/{group_id}", response_model=RosterOut)
def roster(group_id: int, db: Session = Depends(get_db), user: User = Depends(therapist_only)) -> RosterOut:
    group = _own(db, group_id, user)
    with system_privileges(db):
        rows = db.execute(select(GroupMember, User.name, Invoice.status).join(User, User.id == GroupMember.client_id).outerjoin(Invoice, Invoice.id == GroupMember.invoice_id)
                          .where(GroupMember.group_id == group.id, GroupMember.status == "joined").order_by(GroupMember.id)).all()
        members = [MemberOut(id=m.id, name=name or "", shown_name=m.shown_name, paid=paid, joined_at=m.joined_at) for m, name, paid in rows]
    return RosterOut(group=_present(db, [group])[0], members=members)


@router.put("/therapists/me/groups/{group_id}/open", response_model=GroupOut)
def set_open(group_id: int, payload: OpenIn, db: Session = Depends(get_db), user: User = Depends(therapist_only)) -> GroupOut:
    group = _own(db, group_id, user)
    group.open = payload.open
    db.commit()
    return _present(db, [group])[0]


@router.post("/therapists/me/groups/{group_id}/meetings/{meeting_id}/cancel", response_model=RosterOut)
def cancel_meeting(group_id: int, meeting_id: int, db: Session = Depends(get_db), user: User = Depends(therapist_only)) -> RosterOut:
    group = _own(db, group_id, user)
    meeting = db.scalar(select(GroupMeeting).where(GroupMeeting.id == meeting_id, GroupMeeting.group_id == group.id))
    if meeting is None:
        raise HTTPException(status_code=404, detail="Meeting not found")
    if meeting.starts_at <= _now():
        raise HTTPException(status_code=409, detail="This meeting has already started")
    if meeting.cancelled_at is None:
        meeting.cancelled_at = _now()
        when = meeting.starts_at.astimezone(IST).strftime("%A %d %B, %I:%M %p IST")
        for client in _members(db, group.id):
            notify_user(db, client.id, "group_change", "/client/groups")
            outbox.add(db, "email", f"group-cancel:{meeting.id}:{client.id}", {"to": client.email, "subject": "A meeting was cancelled",
                                                                              "body": f"The meeting on {when} will not take place. Log in to Saarthi to see the other dates.\n"})
        db.add(AuditLog(action="group.meeting_cancelled", actor_id=user.id, entity_type="group_meeting", entity_id=meeting.id, details={}))
        db.commit()
    return roster(group_id, db, user)


@router.post("/therapists/me/groups/{group_id}/members/{member_id}/remove", response_model=RosterOut)
def remove_member(group_id: int, member_id: int, db: Session = Depends(get_db), user: User = Depends(therapist_only)) -> RosterOut:
    """Their invoice stays as it is: whether to refund or cancel it is the therapist's decision."""
    group = _own(db, group_id, user)
    member = db.scalar(select(GroupMember).where(GroupMember.id == member_id, GroupMember.group_id == group.id))
    if member is None:
        raise HTTPException(status_code=404, detail="Member not found")
    member.status = "removed"
    notify_user(db, member.client_id, "group_change", "/client/groups")
    db.commit()
    return roster(group_id, db, user)


def _members(db: Session, group_id: int) -> list[User]:
    with system_privileges(db):
        return list(db.scalars(select(User).join(GroupMember, GroupMember.client_id == User.id).where(GroupMember.group_id == group_id, GroupMember.status == "joined", User.is_active.is_(True))))


# ---------- everyone ----------

def _listed(db: Session, therapist_id: int | None = None) -> set[int]:
    return {row[0].user_id for row in public_therapist_query(db, therapist_id)}


@router.get("/groups", response_model=GroupsOut)
def open_groups(therapist_id: int | None = Query(default=None), practice_id: int | None = Query(default=None), db: Session = Depends(get_db)) -> GroupsOut:
    """Public: groups of listed therapists that still take members."""
    now = _now()
    q = select(Group).where(Group.open.is_(True), Group.therapist_user_id.in_(_listed(db, therapist_id))).order_by(Group.id.desc()).limit(100)
    if practice_id is not None:
        q = q.where(Group.therapist_user_id.in_(select(TherapistProfile.user_id).where(TherapistProfile.practice_id == practice_id)))  # where they work now
    return GroupsOut(items=_present(db, [g for g in db.scalars(q) if _next_meeting(db, g.id, now)]))


# ---------- client ----------

def _started(group: GroupOut) -> bool:
    return any(m.starts_at <= _now() and not m.cancelled for m in group.meetings)


@router.get("/client/groups", dependencies=[Depends(client_rate_limit)], response_model=MyGroupsOut)
def joined_groups(db: Session = Depends(get_db), user: User = Depends(client_only)) -> MyGroupsOut:
    with system_privileges(db):  # their own memberships; the group may belong to a practice that is no longer listed
        rows = db.execute(select(GroupMember, Group, Invoice.status).join(Group, Group.id == GroupMember.group_id).outerjoin(Invoice, Invoice.id == GroupMember.invoice_id)
                          .where(GroupMember.client_id == user.id, GroupMember.status == "joined").order_by(Group.id.desc())).all()
        groups = {g.id: g for g in _present(db, [group for _, group, _ in rows])}
        return MyGroupsOut(items=[MyGroup(group=groups[g.id], shown_name=m.shown_name, invoice_id=m.invoice_id, invoice_status=status, can_leave=not _started(groups[g.id])) for m, g, status in rows])


@router.post("/groups/{group_id}/join", dependencies=[Depends(client_rate_limit)], response_model=JoinOut)
def join_group(group_id: int, payload: JoinIn, db: Session = Depends(get_db), user: User = Depends(client_only)) -> JoinOut:
    group = db.scalar(select(Group).where(Group.id == group_id))
    hit = scan_client_text(payload.shown_name)
    if hit is not None:
        # their own therapist knows them; the group's therapist may be the only one they have
        therapists = list(dict.fromkeys([t for t, _ in current_therapists(db, user.id)[:1]] + ([group.therapist_user_id] if group is not None else [])))
        for therapist in therapists:
            raise_risk_alert(db, therapist_user_id=therapist, client_id=user.id, source="group_name", source_id=group_id, match=hit["match"], text=hit["text"])
        db.commit()
        return JoinOut(status="crisis", message=crisis_message(user.language, alerted=bool(therapists)))
    if group is None or group.therapist_user_id not in _listed(db):
        raise HTTPException(status_code=404, detail="Group not found")
    if not payload.agree:
        raise HTTPException(status_code=422, detail="Please agree to keep what is said in the group private")
    with system_privileges(db):  # clients cannot write memberships or invoices themselves
        group = db.scalars(select(Group).where(Group.id == group_id).with_for_update().execution_options(populate_existing=True)).one()  # the last place goes to one person
        member = db.scalar(select(GroupMember).where(GroupMember.group_id == group.id, GroupMember.client_id == user.id))
        if member is not None and member.status == "joined":
            return JoinOut(status="joined", invoice_id=member.invoice_id)
        if member is not None and member.status == "removed":
            raise HTTPException(status_code=409, detail="Please contact the therapist about this group")
        taken = db.scalar(select(func.count(GroupMember.id)).where(GroupMember.group_id == group.id, GroupMember.status == "joined")) or 0
        if not group.open or taken >= group.capacity or not _next_meeting(db, group.id, _now()):
            raise HTTPException(status_code=409, detail="This group is full or closed")
        if member is None:
            member = GroupMember(group_id=group.id, client_id=user.id, therapist_user_id=group.therapist_user_id, status="joined", shown_name="")
            db.add(member)
        before = db.get(Invoice, member.invoice_id) if member.invoice_id else None
        paid = before is not None and before.status in ("paid", "reported") and not before.refunded  # they left and came back
        member.status, member.shown_name, member.joined_at = "joined", payload.shown_name.strip(), _now()
        if not paid:
            member.invoice_id = None
        db.flush()
        if group.fee and not paid:
            profile = db.scalars(select(TherapistProfile).where(TherapistProfile.user_id == group.therapist_user_id)).one()
            member.invoice_id = create_invoice(db, client_id=user.id, therapist=profile, amount=Decimal(group.fee) / 100, description=f"Group: {group.title}",
                                               key=f"group-{member.id}-{int(member.joined_at.timestamp() * 1000)}", due_on=datetime.now(IST).date()).id
        notify_user(db, group.therapist_user_id, "group_joined", "/therapist/groups")
        out = JoinOut(status="joined", invoice_id=member.invoice_id)
        db.commit()
    return out


def leave_groups(db: Session, user_id: int, group_id: int | None = None) -> None:
    """Expects system privileges; the caller commits. An unpaid invoice is cancelled; a paid one is for the therapist to refund."""
    q = select(GroupMember).where(GroupMember.client_id == user_id, GroupMember.status == "joined")
    for member in db.scalars(q if group_id is None else q.where(GroupMember.group_id == group_id)).all():
        member.status = "left"
        invoice = db.get(Invoice, member.invoice_id, with_for_update=True, populate_existing=True) if member.invoice_id else None  # a payment may be arriving
        if invoice is not None and invoice.status == "due":
            invoice.status, invoice.voided_at = "void", _now()
        notify_user(db, member.therapist_user_id, "group_change", "/therapist/groups")


@router.post("/groups/{group_id}/leave", dependencies=[Depends(client_rate_limit)], response_model=MyGroupsOut)
def leave_group(group_id: int, db: Session = Depends(get_db), user: User = Depends(client_only)) -> MyGroupsOut:
    mine = next((g for g in joined_groups(db, user).items if g.group.id == group_id), None)
    if mine is None:
        raise HTTPException(status_code=404, detail="Group not found")
    if not mine.can_leave:
        raise HTTPException(status_code=409, detail="The group has started. Please talk to the therapist about leaving.")
    with system_privileges(db):
        leave_groups(db, user.id, group_id)
        db.commit()
    return joined_groups(db, user)


# ---------- reminders ----------

def _meetings(db: Session, now: datetime) -> Iterator[Appointment]:
    for meeting, member in db.execute(select(GroupMeeting, GroupMember).join(GroupMember, GroupMember.group_id == GroupMeeting.group_id).where(
            GroupMember.status == "joined", GroupMeeting.cancelled_at.is_(None), GroupMeeting.starts_at > now, GroupMeeting.starts_at <= now + timedelta(hours=24))):
        yield Appointment(f"group:{meeting.id}", meeting.starts_at, member.joined_at, (member.client_id,), meeting.therapist_user_id, "/client/groups", "/therapist/groups")


SOURCES.append(_meetings)
