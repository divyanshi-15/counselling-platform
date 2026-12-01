"""Job status API. A job is readable by the user who started it and by admins; nobody else can tell it exists.
Admins can list dead-lettered jobs and requeue them (audited)."""
from __future__ import annotations

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app import jobs
from backend.app.auth import get_current_user, require_roles
from backend.app.db import get_db
from backend.app.models import AuditLog, Job, User, UserRole

router = APIRouter(tags=["jobs"])
admin_only = require_roles(UserRole.admin)


class JobOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    kind: str
    status: str
    attempts: int
    max_tries: int
    last_error: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    dead_at: datetime | None


class AdminJobOut(JobOut):
    practice_id: int | None
    user_id: int | None


@router.get("/jobs/{job_id}", response_model=JobOut)
def get_job(job_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> Job:
    job = db.get(Job, job_id)
    if job is None or (job.user_id != user.id and user.role != UserRole.admin):
        raise HTTPException(status_code=404, detail="Job not found")  # 404, not 403: other people's jobs do not exist
    return job


@router.get("/admin/jobs", response_model=list[AdminJobOut])
def list_jobs(status: Annotated[str, Query(pattern="^(queued|running|retrying|succeeded|dead)$")] = "dead",
              limit: Annotated[int, Query(ge=1, le=200)] = 100, db: Session = Depends(get_db), _: User = Depends(admin_only)):
    return db.scalars(select(Job).where(Job.status == status).order_by(Job.id.desc()).limit(limit)).all()


@router.post("/admin/jobs/{job_id}/requeue", response_model=AdminJobOut)
def requeue_job(job_id: int, db: Session = Depends(get_db), admin: User = Depends(admin_only)):
    job = db.get(Job, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    if job.status not in ("dead", "retrying"):
        raise HTTPException(status_code=409, detail="Only dead or retrying jobs can be requeued")
    db.add(AuditLog(action="job.requeue", actor_id=admin.id, entity_type="job", entity_id=job.id, details={"kind": job.kind}))
    db.commit()
    return jobs.requeue(job_id)
