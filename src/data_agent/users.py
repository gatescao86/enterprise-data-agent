"""Signed-in users and their sessions (hosted mode; schema in db.py).

Without sign-in (AUTH=off) every request acts as LOCAL, which owns every row.
"""

import hashlib
import os
import secrets
import time
import uuid
from contextlib import closing
from dataclasses import dataclass

from data_agent import db as database

SESSION_SECONDS = 30 * 24 * 3600


@dataclass(frozen=True)
class User:
    id: str
    email: str
    name: str
    role: str  # 'owner' or 'trial'

    @property
    def is_owner(self) -> bool:
        return self.role == "owner"


LOCAL = User(id="local", email="", name="You", role="owner")


def owner_emails() -> set[str]:
    """OWNER_EMAILS: comma-separated; these accounts are owners."""
    return {e.strip().lower() for e in os.environ.get("OWNER_EMAILS", "").split(",") if e.strip()}


def get(user_id: str) -> User | None:
    if user_id == LOCAL.id:
        return LOCAL
    with closing(database.connect()) as db:
        row = db.execute(
            "SELECT id, email, name, role FROM users WHERE id = ?", (user_id,)
        ).fetchone()
    return User(*row) if row else None


def is_owner(user_id: str) -> bool:
    user = get(user_id)
    return bool(user and user.is_owner)


def find_account(provider: str, provider_id: str) -> User | None:
    with closing(database.connect()) as db:
        row = db.execute(
            "SELECT id, email, name, role FROM users WHERE provider = ? AND provider_id = ?",
            (provider, provider_id),
        ).fetchone()
    return User(*row) if row else None


def sign_in(provider: str, provider_id: str, email: str, name: str) -> User:
    """The account for this provider identity, made if new. The role follows
    OWNER_EMAILS at every sign-in."""
    role = "owner" if email.lower() in owner_emails() else "trial"
    now = time.time()
    with closing(database.connect()) as db, db:
        db.execute(
            """INSERT INTO users (id, provider, provider_id, email, name, role, created, last_seen)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT (provider, provider_id) DO UPDATE
               SET email = excluded.email, name = excluded.name, role = excluded.role,
                   last_seen = excluded.last_seen""",
            (uuid.uuid4().hex, provider, provider_id, email, name, role, now, now),
        )
    user = find_account(provider, provider_id)
    assert user is not None
    return user


def delete(user_id: str) -> None:
    """Delete the user's row and sessions; the caller deletes their data."""
    with closing(database.connect()) as db, db:
        db.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
        db.execute("DELETE FROM users WHERE id = ?", (user_id,))


def hashed(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def new_session(user_id: str) -> str:
    """A new session token for the cookie; only its hash is stored."""
    token = secrets.token_urlsafe(32)
    with closing(database.connect()) as db, db:
        db.execute(
            "INSERT INTO sessions (token_hash, user_id, expires) VALUES (?, ?, ?)",
            (hashed(token), user_id, time.time() + SESSION_SECONDS),
        )
    return token


def from_session(token: str) -> User | None:
    """The session's user, or None (unknown or expired). Marks the user seen
    (at most hourly: one write per user per hour)."""
    now = time.time()
    with closing(database.connect()) as db, db:
        row = db.execute(
            """SELECT u.id, u.email, u.name, u.role FROM sessions s
               JOIN users u ON u.id = s.user_id
               WHERE s.token_hash = ? AND s.expires > ?""",
            (hashed(token), now),
        ).fetchone()
        if row:
            db.execute(
                "UPDATE users SET last_seen = ? WHERE id = ? AND last_seen < ?",
                (now, row[0], now - 3600),
            )
    return User(*row) if row else None


def inactive_trials(before: float) -> list[User]:
    """Trial users last seen before this time (epoch seconds)."""
    with closing(database.connect()) as db:
        rows = db.execute(
            "SELECT id, email, name, role FROM users WHERE role = 'trial' AND last_seen < ?",
            (before,),
        ).fetchall()
    return [User(*row) for row in rows]


def end_session(token: str) -> None:
    with closing(database.connect()) as db, db:
        db.execute("DELETE FROM sessions WHERE token_hash = ?", (hashed(token),))
