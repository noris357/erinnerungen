#!/bin/sh
# Konsistentes SQLite-Backup (ohne sqlite3-CLI) — 14 Tage Aufbewahrung.
set -eu
exec /root/projects/erinnerungs-app/.venv/bin/python - <<'PY'
import time
from pathlib import Path
import sqlite3

src = Path("/root/projects/erinnerungs-app/data/app.db")
dest_dir = Path("/root/backups/erinnerungen")
dest_dir.mkdir(parents=True, exist_ok=True)
if src.exists():
    stamp = time.strftime("%Y%m%d-%H%M")
    target = dest_dir / f"app-{stamp}.db"
    with sqlite3.connect(src) as s, sqlite3.connect(target) as d:
        s.backup(d)
    cutoff = time.time() - 14 * 86400
    for f in dest_dir.glob("app-*.db"):
        if f.stat().st_mtime < cutoff:
            f.unlink()
PY
