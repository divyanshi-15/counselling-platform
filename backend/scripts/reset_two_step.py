"""Turn two-step login off for someone who lost both their phone and their recovery codes. Check who they are first:
python -m backend.scripts.reset_two_step EMAIL"""
from __future__ import annotations

import sys

from sqlalchemy import delete, select

from backend.app.db import SessionLocal
from backend.app.models import AuditLog, User, UserMfa


def reset(email: str) -> bool:
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.email == email.lower()))
        if user is None:
            return False
        db.execute(delete(UserMfa).where(UserMfa.user_id == user.id))
        user.token_version += 1
        db.add(AuditLog(action="account.two_step_reset", actor_id=user.id, entity_type="user", entity_id=user.id, details={"by": "server operator"}))
        db.commit()
        return True


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: python -m backend.scripts.reset_two_step EMAIL")
    print("Two-step login is off and every device was signed out." if reset(sys.argv[1]) else "No account has that address.")
