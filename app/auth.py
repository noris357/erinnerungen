"""Login, Session, Erst-Einrichtung."""
from __future__ import annotations

import os
import secrets
import time
from collections import defaultdict

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError, VerificationError, InvalidHashError
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

from . import db

COOKIE = "sid"
MAX_AGE = 60 * 60 * 24 * 30  # 30 Tage

_ph = PasswordHasher()
_fails: dict[str, list[float]] = defaultdict(list)
_secret_cache: str | None = None


# ---------- Secret ----------
def secret_key() -> str:
    global _secret_cache
    if _secret_cache:
        return _secret_cache
    path = db.DATA / ".secret"
    if path.exists():
        _secret_cache = path.read_text().strip()
    else:
        _secret_cache = secrets.token_hex(32)
        path.write_text(_secret_cache)
        os.chmod(path, 0o600)
    return _secret_cache


# ---------- Benutzer ----------
def has_user() -> bool:
    with db.connect() as conn:
        return conn.execute("SELECT 1 FROM users WHERE id = 1").fetchone() is not None


def set_password(password: str) -> None:
    from datetime import datetime, timezone

    h = _ph.hash(password)
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO users(id, password_hash, created_at) VALUES(1, ?, ?) "
            "ON CONFLICT(id) DO UPDATE SET password_hash = excluded.password_hash",
            (h, now),
        )
        conn.commit()


def check_password(password: str) -> bool:
    with db.connect() as conn:
        row = conn.execute("SELECT password_hash FROM users WHERE id = 1").fetchone()
    if not row:
        return False
    try:
        return _ph.verify(row["password_hash"], password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


# ---------- Setup-Token ----------
def setup_token() -> str | None:
    path = db.DATA / "setup-token.txt"
    return path.read_text().strip() if path.exists() else None


def new_setup_token() -> str:
    token = secrets.token_urlsafe(24)
    path = db.DATA / "setup-token.txt"
    path.write_text(token)
    os.chmod(path, 0o600)
    return token


def clear_setup_token() -> None:
    (db.DATA / "setup-token.txt").unlink(missing_ok=True)


# ---------- Session ----------
def _serializer() -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(secret_key(), salt="session")


def make_session() -> str:
    return _serializer().dumps({"u": 1})


def session_valid(value: str | None) -> bool:
    if not value:
        return False
    try:
        data = _serializer().loads(value, max_age=MAX_AGE)
    except (BadSignature, SignatureExpired):
        return False
    return data.get("u") == 1


# ---------- Rate-Limit ----------
def too_many_fails(ip: str, limit: int = 6, window: int = 600) -> bool:
    now = time.time()
    _fails[ip] = [t for t in _fails.get(ip, []) if now - t < window]
    return len(_fails[ip]) >= limit


def note_fail(ip: str) -> None:
    _fails[ip].append(time.time())


def clear_fails(ip: str) -> None:
    _fails.pop(ip, None)
