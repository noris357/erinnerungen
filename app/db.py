"""SQLite-Anbindung und Schema-Init."""
from __future__ import annotations

import os
import pathlib
import sqlite3

BASE = pathlib.Path(__file__).resolve().parent.parent
DATA = pathlib.Path(os.environ.get("APP_DATA", BASE / "data"))
DB_PATH = DATA / "app.db"
SCHEMA = pathlib.Path(__file__).resolve().parent / "schema.sql"


def connect() -> sqlite3.Connection:
    DATA.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init() -> None:
    DATA.mkdir(parents=True, exist_ok=True)
    (DATA / "assets").mkdir(exist_ok=True)
    conn = connect()
    conn.executescript(SCHEMA.read_text())
    conn.commit()
    conn.close()


def get(key: str) -> str | None:
    with connect() as conn:
        row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else None


def put(key: str, value: str) -> None:
    with connect() as conn:
        conn.execute(
            "INSERT INTO meta(key, value) VALUES(?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )
        conn.commit()


def audit(action: str, detail: str = "") -> None:
    from datetime import datetime, timezone

    with connect() as conn:
        conn.execute(
            "INSERT INTO audit(action, detail, created_at) VALUES(?, ?, ?)",
            (action, detail, datetime.now(timezone.utc).isoformat(timespec="seconds")),
        )
        conn.commit()
