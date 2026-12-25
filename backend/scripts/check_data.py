"""Can this app read what is in its database? `python -m backend.scripts.check_data` opens one row of every encrypted column.
A deploy with the wrong CLINICAL_KEYS, or a backup nobody could use, fails here and not in front of a therapist."""
from __future__ import annotations

import sys

from sqlalchemy import func, select

from backend.app.db import Base, SessionLocal
from backend.app.models import User
from backend.scripts.reencrypt import encrypted_columns


def check(db) -> tuple[int, int]:
    """(users, encrypted values opened). Raises when one cannot be opened."""
    opened = 0
    for table, name, _, _ in encrypted_columns():
        column = Base.metadata.tables[table].c[name]
        opened += len(db.scalars(select(column).where(column.is_not(None)).limit(1)).all())
    return db.scalar(select(func.count(User.id))) or 0, opened


if __name__ == "__main__":
    with SessionLocal() as session:
        try:
            users, values = check(session)
        except Exception as exc:  # noqa: BLE001 - any failure means the data is not usable
            sys.exit(f"DATA CHECK FAILED: {type(exc).__name__}. Is CLINICAL_KEYS the key this data was written with?")
    print(f"data check OK: {users} accounts, {values} encrypted values opened")
