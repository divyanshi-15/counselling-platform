"""Create an admin user: python -m backend.scripts.create_admin EMAIL [--reset]. Only way (besides seed) to get an admin.
The password is asked for, so it is not left in the shell history. --reset gives an existing admin a new one and signs them out."""
from __future__ import annotations

import getpass
import sys

from sqlalchemy import select

from backend.app.auth import hash_password
from backend.app.db import SessionLocal
from backend.app.models import User, UserRole


def create_admin(db, email: str, password: str) -> User:
    if len(password) < 8:
        raise ValueError("Password must be at least 8 characters")
    email = email.lower()
    if db.scalar(select(User).where(User.email == email)) is not None:
        raise ValueError("User already exists")
    user = User(email=email, password_hash=hash_password(password), role=UserRole.admin, language="en",
                name="Admin", is_verified=True)
    db.add(user)
    db.commit()
    return user


def reset_admin(db, email: str, password: str) -> User:
    if len(password) < 8:
        raise ValueError("Password must be at least 8 characters")
    user = db.scalar(select(User).where(User.email == email.lower(), User.role == UserRole.admin))
    if user is None:
        raise ValueError("There is no admin with this email")
    user.password_hash, user.token_version = hash_password(password), user.token_version + 1
    db.commit()
    return user


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if a and a != "--reset"]
    if len(args) != 1:
        sys.exit("usage: make create-admin EMAIL=...   (or make reset-admin EMAIL=...)")
    secret = getpass.getpass("Password (8 or more characters): ")
    if secret != getpass.getpass("The same password again: "):
        sys.exit("The two passwords are different")
    with SessionLocal() as session:
        try:
            (reset_admin if "--reset" in sys.argv else create_admin)(session, args[0], secret)
        except ValueError as exc:
            sys.exit(str(exc))
    print("Password changed." if "--reset" in sys.argv else "Admin created.")
