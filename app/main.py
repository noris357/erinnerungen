"""Erinnerungen — Projekt- und Aufgaben-App (Stufe 0/1)."""
from __future__ import annotations

import os
import re
import shutil
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote

from fastapi import HTTPException, FastAPI, File, Form, Request, UploadFile
from fastapi.responses import JSONResponse
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from . import auth, db
from .icons import COLOR_NAMES, COLORS, ICON_NAMES, ICONS

BASE = Path(__file__).resolve().parent
SECURE_COOKIE = os.environ.get("APP_SECURE_COOKIE", "1") == "1"
AUTH_ENABLED = os.environ.get("APP_AUTH", "0") == "1"
WEEKDAYS = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]

app = FastAPI(title="Erinnerungen", docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory=BASE / "static"), name="static")
templates = Jinja2Templates(directory=str(BASE / "templates"))

db.init()
if not auth.has_user() and not auth.setup_token():
    token = auth.new_setup_token()
    print(f"[setup] Ersteinrichtung: /setup?token={token}", flush=True)


# ---------------------------------------------------------------- Helfer
def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def slugify(name: str) -> str:
    s = name.lower()
    for a, b in [("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss")]:
        s = s.replace(a, b)
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    return s or "projekt"


def fmt_due(value: str | None) -> str:
    if not value:
        return ""
    try:
        d = date.fromisoformat(value[:10])
    except ValueError:
        return value
    today = date.today()
    if d == today:
        return "heute"
    if d == today + timedelta(days=1):
        return "morgen"
    if d.year != today.year:
        return d.strftime("%d.%m.%Y")
    return f"{WEEKDAYS[d.weekday()]}, {d.day}.{d.month}."


def due_class(value: str | None, status: str) -> str:
    if not value or status == "erledigt":
        return ""
    try:
        d = date.fromisoformat(value[:10])
    except ValueError:
        return ""
    today = date.today()
    if d < today:
        return "over"
    if d == today:
        return "today"
    return ""


CADENCES = [("taeglich", "täglich"), ("woechentlich", "wöchentlich"), ("monatlich", "monatlich")]


def next_occurrence(cadence: str | None, weekday: int | None, base: date | None = None) -> date:
    """Nächster fälliger Tag einer Routine (heute zählt mit)."""
    base = base or date.today()
    if cadence == "taeglich":
        return base
    if cadence == "monatlich":
        return base
    target = weekday if weekday is not None else base.weekday()
    delta = (target - base.weekday()) % 7
    return base + timedelta(days=delta)


def advance(cadence: str | None, weekday: int | None, start: date) -> date:
    """Nächster Lauf nach `start`."""
    if cadence == "taeglich":
        return start + timedelta(days=1)
    if cadence == "monatlich":
        month = start.month % 12 + 1
        year = start.year + (1 if start.month == 12 else 0)
        day = min(start.day, 28)
        return date(year, month, day)
    target = weekday if weekday is not None else start.weekday()
    delta = (target - start.weekday()) % 7 or 7
    return start + timedelta(days=delta)


def advance_recur(base: date, unit: str, n: int) -> date:
    """Nächste Fälligkeit einer wiederkehrenden Aufgabe."""
    if unit == "day":
        return base + timedelta(days=n)
    if unit == "week":
        return base + timedelta(weeks=n)
    if unit == "month":
        month = (base.month - 1 + n) % 12 + 1
        year = base.year + (base.month - 1 + n) // 12
        day = min(base.day, 28)
        return date(year, month, day)
    if unit == "year":
        return date(base.year + n, base.month, min(base.day, 28))
    return base


def recur_label(unit: str | None, n: int | None) -> str:
    if not unit or not n:
        return ""
    if unit == "day":
        return "täglich" if n == 1 else f"alle {n} Tage"
    if unit == "week":
        return "wöchentlich" if n == 1 else f"alle {n} Wochen"
    if unit == "month":
        return "monatlich" if n == 1 else f"alle {n} Monate"
    if unit == "year":
        return "jährlich" if n == 1 else f"alle {n} Jahre"
    return ""


def routine_label(cadence: str | None, weekday: int | None, time_str: str | None) -> str:
    if cadence == "taeglich":
        label = "täglich"
    elif cadence == "monatlich":
        label = "monatlich"
    else:
        label = f"jeden {WEEKDAYS[weekday]}" if weekday is not None else "wöchentlich"
    return f"{label}, {time_str}" if time_str else label


def parse_quick(text: str) -> tuple[str, str | None, str | None]:
    """'Titel #projekt !morgen' -> (Titel, Projekt-Slug, Fälligkeit)."""
    project = None
    due = None
    words = []
    for tok in text.split():
        if tok.startswith("#") and len(tok) > 1:
            project = tok[1:].strip().lower()
        elif tok == "!heute":
            due = date.today().isoformat()
        elif tok == "!morgen":
            due = (date.today() + timedelta(days=1)).isoformat()
        elif re.fullmatch(r"!\d{1,2}\.\d{1,2}\.?", tok):
            parts = tok[1:].rstrip(".").split(".")
            try:
                due = date(date.today().year, int(parts[1]), int(parts[0])).isoformat()
            except ValueError:
                words.append(tok)
        else:
            words.append(tok)
    return " ".join(words).strip(), project, due


def project_exists(pid: int) -> bool:
    with db.connect() as conn:
        return conn.execute("SELECT 1 FROM projects WHERE id = ?", (pid,)).fetchone() is not None


def ctx(request: Request, **kw) -> dict:
    with db.connect() as conn:
        projects = [dict(r) for r in conn.execute(
            "SELECT p.*, (SELECT COUNT(*) FROM tasks t WHERE t.project_id = p.id AND t.status='offen') AS open_tasks "
            "FROM projects p WHERE p.archived_at IS NULL AND p.kind IN ('projekt', 'routine') "
            "ORDER BY p.kind, p.name COLLATE NOCASE")]
        projects = [p for p in projects if p["open_tasks"] > 0][:9]
        areas = [r[0] for r in conn.execute(
            "SELECT DISTINCT area FROM projects WHERE area IS NOT NULL AND area != '' "
            "AND archived_at IS NULL ORDER BY area COLLATE NOCASE")]
    base = {
        "request": request,
        "projects": projects,
        "ICONS": ICONS,
        "ICON_NAMES": ICON_NAMES,
        "COLORS": COLORS,
        "areas": areas,
        "CADENCES": CADENCES,
        "routine_label": routine_label,
        "recur_label": recur_label,
        "COLOR_NAMES": COLOR_NAMES,
        "fmt_due": fmt_due,
        "due_class": due_class,
        "today_label": datetime.now().strftime("%d.%m.%Y"),
        "auth_enabled": AUTH_ENABLED,
    }
    base.update(kw)
    return base


def logged_in(request: Request) -> bool:
    return auth.session_valid(request.cookies.get(auth.COOKIE))


def guard(request: Request) -> RedirectResponse | None:
    if not AUTH_ENABLED:
        return None
    if not auth.has_user():
        return RedirectResponse("/setup", status_code=303)
    if not logged_in(request):
        return RedirectResponse("/login?next=" + request.url.path, status_code=303)
    return None


def set_session(response: Response) -> None:
    response.set_cookie(
        auth.COOKIE, auth.make_session(), max_age=auth.MAX_AGE,
        httponly=True, samesite="lax", secure=SECURE_COOKIE, path="/",
    )


# ---------------------------------------------------------------- Seiten
@app.get("/healthz")
def healthz():
    try:
        with db.connect() as conn:
            conn.execute("SELECT 1").fetchone()
    except Exception as exc:  # noqa: BLE001
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)
    return {"ok": True}


@app.get("/setup", response_class=HTMLResponse)
def setup_page(request: Request, token: str = ""):
    if not AUTH_ENABLED:
        return RedirectResponse("/", status_code=303)
    if auth.has_user():
        return RedirectResponse("/", status_code=303)
    expected = auth.setup_token() or ""
    ok = bool(expected) and token == expected
    return templates.TemplateResponse(request, "setup.html", ctx(request, token_ok=ok, token=token))


@app.post("/setup")
def setup_submit(request: Request, token: str = Form(""), password: str = Form(""), password2: str = Form("")):
    expected = auth.setup_token() or ""
    if not expected or token != expected:
        return templates.TemplateResponse(request,
            "setup.html", ctx(request, token_ok=False, token=token, error="Der Einrichtungs-Link ist ungültig oder abgelaufen."),
            status_code=400)
    if len(password) < 12:
        return templates.TemplateResponse(request,
            "setup.html", ctx(request, token_ok=True, token=token, error="Mindestens 12 Zeichen."), status_code=400)
    if password != password2:
        return templates.TemplateResponse(request,
            "setup.html", ctx(request, token_ok=True, token=token, error="Die Passwörter stimmen nicht überein."), status_code=400)
    auth.set_password(password)
    auth.clear_setup_token()
    db.audit("setup", "Benutzerkonto angelegt")
    resp = RedirectResponse("/", status_code=303)
    set_session(resp)
    return resp


@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request, next: str = "/"):
    if not AUTH_ENABLED:
        return RedirectResponse("/", status_code=303)
    if not auth.has_user():
        return RedirectResponse("/setup", status_code=303)
    if logged_in(request):
        return RedirectResponse("/", status_code=303)
    return templates.TemplateResponse(request, "login.html", ctx(request, next=next, error=None))


@app.post("/login")
def login_submit(request: Request, password: str = Form(""), next: str = Form("/")):
    ip = request.client.host if request.client else "?"
    if auth.too_many_fails(ip):
        return templates.TemplateResponse(request,
            "login.html", ctx(request, next=next, error="Zu viele Fehlversuche. In 10 Minuten nochmal."), status_code=429)
    if not auth.check_password(password):
        auth.note_fail(ip)
        db.audit("login_fail", ip)
        return templates.TemplateResponse(request,
            "login.html", ctx(request, next=next, error="Passwort falsch."), status_code=401)
    auth.clear_fails(ip)
    db.audit("login", ip)
    target = next if next.startswith("/") and not next.startswith("//") else "/"
    resp = RedirectResponse(target, status_code=303)
    set_session(resp)
    return resp


@app.post("/logout")
def logout():
    resp = RedirectResponse("/login", status_code=303)
    resp.delete_cookie(auth.COOKIE, path="/")
    return resp


@app.get("/", response_class=HTMLResponse)
def today_page(request: Request):
    if (redir := guard(request)):
        return redir
    today = date.today().isoformat()
    week_end = (date.today() + timedelta(days=7)).isoformat()
    with db.connect() as conn:
        rows = [dict(r) for r in conn.execute(
            "SELECT t.*, p.name AS project_name, p.symbol AS project_symbol, p.color AS project_color "
            "FROM tasks t LEFT JOIN projects p ON p.id = t.project_id "
            "WHERE t.status = 'offen' AND (p.kind IS NULL OR p.kind != 'routine') "
            "ORDER BY (t.due IS NULL), t.due, t.id")]
    overdue = [r for r in rows if r["due"] and r["due"] < today]
    due_today = [r for r in rows if r["due"] == today]
    week = [r for r in rows if r["due"] and today < r["due"] <= week_end]
    later = [r for r in rows if r["due"] and r["due"] > week_end]
    nodate = [r for r in rows if not r["due"]]
    with db.connect() as conn:
        routines = []
        for row in conn.execute(
                "SELECT * FROM projects WHERE kind = 'routine' AND archived_at IS NULL "
                "ORDER BY name COLLATE NOCASE"):
            r = dict(row)
            if r["cadence"]:
                # Takt-Routine: Schritte erscheinen nur am Lauf-Tag
                if not r["next_run"] or r["next_run"] > today:
                    continue
                due = [dict(t) for t in conn.execute(
                    "SELECT * FROM tasks WHERE project_id = ? AND status = 'offen' ORDER BY id",
                    (r["id"],))]
            else:
                due = [dict(t) for t in conn.execute(
                    "SELECT * FROM tasks WHERE project_id = ? AND status = 'offen' "
                    "AND due IS NOT NULL AND due <= ? ORDER BY due, id", (r["id"], today))]
            if not due:
                continue
            r["due_tasks"] = due
            r["due_count"] = len(due)
            r["has_recur"] = any(t["recur_unit"] for t in due)
            routines.append(r)
    return templates.TemplateResponse(request, "heute.html", ctx(
        request, groups=[("Überfällig", "over", overdue), ("Heute", "today", due_today),
                         ("Diese Woche", "", week), ("Später", "", later)],
        total=len(rows) - len(nodate), routines=routines))


@app.post("/tasks")
def create_task(request: Request, title: str = Form(""), project_id: str = Form("")):
    if (redir := guard(request)):
        return redir
    text, slug, due = parse_quick(title.strip())
    if not text:
        return RedirectResponse("/", status_code=303)
    pid = int(project_id) if project_id.isdigit() else None
    if pid is None and slug:
        with db.connect() as conn:
            row = conn.execute("SELECT id FROM projects WHERE slug = ?", (slug,)).fetchone()
            pid = row["id"] if row else None
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO tasks(project_id, title, due, created_at) VALUES(?,?,?,?)",
            (pid, text, due, now_iso()))
        conn.commit()
    db.audit("task_create", text)
    return RedirectResponse(request.headers.get("referer", "/"), status_code=303)


def _back(request: Request, fallback: str = "/") -> RedirectResponse:
    ref = request.headers.get("referer") or ""
    host = request.headers.get("host") or ""
    if ref and host and host in ref:
        return RedirectResponse(ref, status_code=303)
    return RedirectResponse(fallback, status_code=303)


RECUR_OPTIONS = [
    ("kein Intervall", "none"),
    ("täglich", "day:1"),
    ("alle 2 Tage", "day:2"),
    ("alle 3 Tage", "day:3"),
    ("alle 5 Tage", "day:5"),
    ("alle 8 Tage", "day:8"),
    ("wöchentlich", "week:1"),
    ("alle 2 Wochen", "week:2"),
    ("monatlich", "month:1"),
    ("alle 3 Monate", "month:3"),
    ("halbjährlich", "month:6"),
    ("jährlich", "year:1"),
]
templates.env.globals["RECUR_OPTIONS"] = RECUR_OPTIONS


@app.post("/tasks/{task_id}/due")
def task_set_due(request: Request, task_id: int, due: str = Form("")):
    """Datum einer Aufgabe setzen oder löschen (leeres Feld = kein Datum)."""
    if (redir := guard(request)):
        return redir
    value = due.strip() or None
    with db.connect() as conn:
        row = conn.execute("SELECT project_id, title FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if row is None:
            raise HTTPException(404)
        conn.execute("UPDATE tasks SET due = ? WHERE id = ?", (value, task_id))
        conn.commit()
    db.audit("task.due", f"{row['title']} -> {value or 'ohne Datum'}")
    return _back(request, f"/projekt/{row['project_id']}")


@app.post("/projekt/{project_id}/reorder")
def project_reorder(request: Request, project_id: int, order: str = Form("")):
    """Neue Reihenfolge der offenen Punkte (kommagetrennte IDs) übernehmen."""
    if (redir := guard(request)):
        return redir
    ids = [int(x) for x in order.split(",") if x.strip().isdigit()]
    with db.connect() as conn:
        valid = {r["id"] for r in conn.execute(
            "SELECT id FROM tasks WHERE project_id = ? AND status != 'erledigt'", (project_id,))}
        ids = [i for i in ids if i in valid]
        for pos, tid in enumerate(ids, start=1):
            conn.execute("UPDATE tasks SET rank = ? WHERE id = ?", (pos, tid))
        conn.commit()
    return JSONResponse({"ok": True, "count": len(ids)})


@app.post("/tasks/{task_id}/delete")
def task_delete(request: Request, task_id: int):
    """Einzelnen Punkt/Schritt löschen."""
    if (redir := guard(request)):
        return redir
    with db.connect() as conn:
        row = conn.execute("SELECT project_id, title FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if row is None:
            raise HTTPException(404)
        conn.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
        conn.commit()
    db.audit("task.delete", f"{row['title']} (id {task_id})")
    return _back(request, f"/projekt/{row['project_id']}")


@app.post("/tasks/{task_id}/move")
def task_move(request: Request, task_id: int, direction: str = Form("")):
    """Punkt innerhalb seiner Routine/Liste nach oben/unten schieben."""
    if (redir := guard(request)):
        return redir
    with db.connect() as conn:
        row = conn.execute("SELECT project_id FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if row is None:
            raise HTTPException(404)
        pid = row["project_id"]
        ids = [r["id"] for r in conn.execute(
            "SELECT id FROM tasks WHERE project_id = ? AND status != 'erledigt' "
            "ORDER BY COALESCE(rank, 999999), id", (pid,))]
        if task_id in ids:
            i = ids.index(task_id)
            j = i - 1 if direction == "up" else i + 1
            if 0 <= j < len(ids):
                ids[i], ids[j] = ids[j], ids[i]
                for pos, tid in enumerate(ids, start=1):
                    conn.execute("UPDATE tasks SET rank = ? WHERE id = ?", (pos, tid))
                conn.commit()
    return _back(request, f"/projekt/{pid}")


@app.post("/tasks/{task_id}/recur")
def task_set_recur(request: Request, task_id: int, recur: str = Form("")):
    """Intervall einer Aufgabe setzen (nur Routine-Punkte)."""
    if (redir := guard(request)):
        return redir
    unit, n = None, None
    raw = (recur or "").strip()
    if raw and raw != "none" and ":" in raw:
        u, _, num = raw.partition(":")
        if u in {"day", "week", "month", "year"} and num.isdigit() and int(num) > 0:
            unit, n = u, int(num)
    with db.connect() as conn:
        row = conn.execute("SELECT project_id, title FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if row is None:
            raise HTTPException(404)
        conn.execute("UPDATE tasks SET recur_unit = ?, recur_n = ? WHERE id = ?", (unit, n, task_id))
        conn.commit()
    db.audit("task.recur", f"{row['title']} -> {unit or 'ohne Intervall'}:{n or ''}")
    return _back(request, f"/projekt/{row['project_id']}")


@app.post("/projekt/{project_id}/frist")
def project_set_due(request: Request, project_id: int, due: str = Form("")):
    """Frist eines Projekts setzen oder entfernen."""
    if (redir := guard(request)):
        return redir
    value = due.strip() or None
    with db.connect() as conn:
        if conn.execute("SELECT 1 FROM projects WHERE id = ?", (project_id,)).fetchone() is None:
            raise HTTPException(404)
        conn.execute("UPDATE projects SET due = ? WHERE id = ?", (value, project_id))
        conn.commit()
    return _back(request, f"/projekt/{project_id}")


@app.post("/routine/{routine_id}/delete")
def routine_delete(request: Request, routine_id: int):
    """Ganze Routine mit allen Punkten und Läufen löschen."""
    if (redir := guard(request)):
        return redir
    with db.connect() as conn:
        row = conn.execute("SELECT name, kind FROM projects WHERE id = ?", (routine_id,)).fetchone()
        if row is None:
            raise HTTPException(404)
        if row["kind"] != "routine":
            raise HTTPException(400)
        conn.execute("DELETE FROM routine_runs WHERE project_id = ?", (routine_id,))
        conn.execute("DELETE FROM tasks WHERE project_id = ?", (routine_id,))
        conn.execute("DELETE FROM notes WHERE project_id = ?", (routine_id,))
        conn.execute("DELETE FROM assets WHERE project_id = ?", (routine_id,))
        conn.execute("DELETE FROM projects WHERE id = ?", (routine_id,))
        conn.commit()
    db.audit("routine.delete", f"{row['name']} (id {routine_id})")
    return RedirectResponse("/routinen", status_code=303)


@app.post("/routine/{project_id}/naechster")
def routine_set_next(request: Request, project_id: int, next_run: str = Form("")):
    """Nächsten Lauf einer Routine von Hand verschieben."""
    if (redir := guard(request)):
        return redir
    value = next_run.strip() or None
    with db.connect() as conn:
        if conn.execute("SELECT 1 FROM projects WHERE id = ?", (project_id,)).fetchone() is None:
            raise HTTPException(404)
        conn.execute("UPDATE projects SET next_run = ? WHERE id = ?", (value, project_id))
        conn.commit()
    return _back(request, f"/projekt/{project_id}")


@app.post("/tasks/{task_id}/toggle")
def toggle_task(request: Request, task_id: int):
    if (redir := guard(request)):
        return redir
    with db.connect() as conn:
        row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if row:
            done = row["status"] != "erledigt"
            if done:
                if row["recur_unit"] and row["recur_n"]:
                    # wiederkehrender Schritt: durchstreichen + nächsten Termin vorplanen
                    start = date.today()
                    if row["due"]:
                        try:
                            start = max(start, date.fromisoformat(row["due"][:10]))
                        except ValueError:
                            pass
                    nxt = advance_recur(start, row["recur_unit"], row["recur_n"]).isoformat()
                    conn.execute("UPDATE tasks SET status = 'erledigt', due = ?, last_done = ?, done_at = ? "
                                 "WHERE id = ?", (nxt, now_iso(), now_iso(), task_id))
                else:
                    conn.execute("UPDATE tasks SET status = 'erledigt', done_at = ? WHERE id = ?",
                                 (now_iso(), task_id))
            else:
                conn.execute("UPDATE tasks SET status = 'offen', done_at = NULL WHERE id = ?", (task_id,))
            conn.commit()
    return RedirectResponse(request.headers.get("referer", "/"), status_code=303)


@app.get("/projekte", response_class=HTMLResponse)
def projects_page(request: Request, bereich: str = ""):
    if (redir := guard(request)):
        return redir
    sql = ("SELECT p.*, "
           "(SELECT COUNT(*) FROM tasks t WHERE t.project_id = p.id AND t.status='offen') AS open_tasks, "
           "(SELECT COUNT(*) FROM tasks t WHERE t.project_id = p.id) AS all_tasks "
           "FROM projects p WHERE p.archived_at IS NULL AND p.kind = 'projekt'")
    params: list = []
    if bereich:
        sql += " AND p.area = ?"
        params.append(bereich)
    sql += " ORDER BY COALESCE(p.rank, 9999), p.name COLLATE NOCASE"
    with db.connect() as conn:
        rows = [dict(r) for r in conn.execute(sql, params)]
    for pos, row in enumerate(rows, start=1):
        row["pos"] = pos
    return templates.TemplateResponse(request, "projekte.html", ctx(request, rows=rows, bereich=bereich))


@app.post("/projekte/{project_id}/move")
def move_project(request: Request, project_id: int, direction: str = Form(""), bereich: str = Form("")):
    if (redir := guard(request)):
        return redir
    with db.connect() as conn:
        ids = [r["id"] for r in conn.execute(
            "SELECT id FROM projects WHERE kind = 'projekt' AND archived_at IS NULL "
            "ORDER BY COALESCE(rank, 9999), name COLLATE NOCASE")]
        if project_id in ids:
            i = ids.index(project_id)
            j = i - 1 if direction == "up" else i + 1
            if 0 <= j < len(ids):
                ids[i], ids[j] = ids[j], ids[i]
                for pos, pid in enumerate(ids, start=1):
                    conn.execute("UPDATE projects SET rank = ? WHERE id = ?", (pos, pid))
                conn.commit()
    target = "/projekte" + (f"?bereich={quote(bereich)}" if bereich else "")
    return RedirectResponse(target, status_code=303)


@app.post("/projekte")
def create_project(request: Request, name: str = Form(""), symbol: str = Form("folder"),
                   color: str = Form("#1e6b57"), area: str = Form(""), due: str = Form(""),
                   kind: str = Form("projekt"), cadence: str = Form("woechentlich"),
                   weekday: str = Form("5"), time: str = Form("09:00")):
    if (redir := guard(request)):
        return redir
    name = name.strip()
    if not name:
        return RedirectResponse("/projekte", status_code=303)
    kind = kind if kind in ("projekt", "routine", "idee", "liste") else "projekt"
    slug = slugify(name)
    with db.connect() as conn:
        n = 2
        base = slug
        while conn.execute("SELECT 1 FROM projects WHERE slug = ?", (slug,)).fetchone():
            slug = f"{base}-{n}"
            n += 1
        wd = int(weekday) if weekday.isdigit() and 0 <= int(weekday) <= 6 else None
        next_run = (next_occurrence(cadence, wd).isoformat() if kind == "routine" else None)
        next_rank = conn.execute(
            "SELECT COALESCE(MAX(rank), 0) + 1 FROM projects WHERE kind = 'projekt'").fetchone()[0]
        conn.execute(
            "INSERT INTO projects(name, slug, symbol, color, area, due, created_at, kind, cadence, weekday, time,"
            " next_run, rank) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (name, slug, symbol if symbol in ICONS else "folder", color, area.strip(), due or None, now_iso(),
             kind, (cadence if kind == "routine" else None), wd if kind == "routine" else None,
             (time or None) if kind == "routine" else None, next_run, next_rank if kind == "projekt" else None))
        conn.commit()
    db.audit("project_create", f"{kind}: {name}")
    target = {"routine": "/routinen", "idee": "/ideen", "liste": "/listen"}.get(kind, "/projekte")
    return RedirectResponse(target, status_code=303)


@app.get("/projekt/{project_id}", response_class=HTMLResponse)
def project_page(request: Request, project_id: int):
    if (redir := guard(request)):
        return redir
    with db.connect() as conn:
        project = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
        if not project:
            return RedirectResponse("/projekte", status_code=303)
        p = dict(project)
        tasks = [dict(r) for r in conn.execute(
            "SELECT * FROM tasks WHERE project_id = ? "
            "ORDER BY CASE WHEN status = 'erledigt' THEN 1 ELSE 0 END, COALESCE(rank, 999999), id", (project_id,))]
        notes = [dict(r) for r in conn.execute(
            "SELECT * FROM notes WHERE project_id = ? ORDER BY id DESC", (project_id,))]
        assets = [dict(r) for r in conn.execute(
            "SELECT * FROM assets WHERE project_id = ? ORDER BY id DESC", (project_id,))]
        runs = [dict(r) for r in conn.execute(
            "SELECT * FROM routine_runs WHERE project_id = ? ORDER BY run_date DESC LIMIT 8", (project_id,))]
        milestones = [dict(r) for r in conn.execute(
            "SELECT * FROM milestones WHERE project_id = ? ORDER BY COALESCE(rank, 9999), id", (project_id,))]
    for ms in milestones:
        ms_tasks = [t for t in tasks if t["milestone_id"] == ms["id"]]
        ms["tasks_open"] = [t for t in ms_tasks if t["status"] != "erledigt"]
        ms["tasks_done"] = [t for t in ms_tasks if t["status"] == "erledigt"]
    tasks_free = [t for t in tasks if not t["milestone_id"]]
    tasks_open = [t for t in tasks_free if t["status"] != "erledigt"]
    tasks_done = [t for t in tasks_free if t["status"] == "erledigt"]
    done = len([t for t in tasks if t["status"] == "erledigt"])
    pct = round(100 * done / len(tasks)) if tasks else 0
    return templates.TemplateResponse(request, "projekt.html", ctx(
        request, p=p, tasks=tasks, tasks_open=tasks_open, tasks_done=tasks_done,
        notes=notes, assets=assets, pct=pct, milestones=milestones,
        open_count=len(tasks_open), runs=runs,
        steps_open=len([t for t in tasks if t["status"] != "erledigt"])))


@app.post("/projekt/{project_id}/task")
def project_task(request: Request, project_id: int, title: str = Form(""), due: str = Form(""),
                 interval: str = Form("")):
    if (redir := guard(request)):
        return redir
    if not project_exists(project_id):
        return RedirectResponse("/projekte", status_code=303)
    text, _, quick_due = parse_quick(title.strip())
    if not text:
        return RedirectResponse(f"/projekt/{project_id}", status_code=303)
    unit, n = None, None
    if interval:
        import re as _re

        m2 = _re.fullmatch(r"(\d+)([dwmy])", interval)
        if m2:
            n = int(m2.group(1))
            unit = {"d": "day", "w": "week", "m": "month", "y": "year"}[m2.group(2)]
    with db.connect() as conn:
        conn.execute("INSERT INTO tasks(project_id, title, due, created_at, recur_unit, recur_n, rank) "
                     "VALUES(?,?,?,?,?,?, "
                     "(SELECT COALESCE(MAX(rank), 0) + 1 FROM tasks WHERE project_id = ?))",
                     (project_id, text, due or quick_due, now_iso(), unit, n, project_id))
        conn.commit()
    return RedirectResponse(f"/projekt/{project_id}", status_code=303)


@app.post("/projekt/{project_id}/note")
def project_note(request: Request, project_id: int, title: str = Form(""), body: str = Form("")):
    if (redir := guard(request)):
        return redir
    if not project_exists(project_id):
        return RedirectResponse("/projekte", status_code=303)
    if body.strip():
        with db.connect() as conn:
            conn.execute("INSERT INTO notes(project_id, title, body, created_at) VALUES(?,?,?,?)",
                         (project_id, title.strip(), body.strip(), now_iso()))
            conn.commit()
    return RedirectResponse(f"/projekt/{project_id}", status_code=303)


@app.post("/projekt/{project_id}/link")
def project_link(request: Request, project_id: int, name: str = Form(""), url: str = Form("")):
    if (redir := guard(request)):
        return redir
    if not project_exists(project_id):
        return RedirectResponse("/projekte", status_code=303)
    url = url.strip()
    if url:
        with db.connect() as conn:
            conn.execute("INSERT INTO assets(project_id, kind, name, target, created_at) VALUES(?,?,?,?,?)",
                         (project_id, "link", name.strip() or url, url, now_iso()))
            conn.commit()
    return RedirectResponse(f"/projekt/{project_id}", status_code=303)


@app.post("/projekt/{project_id}/file")
async def project_file(request: Request, project_id: int, upload: UploadFile = File(...)):
    if (redir := guard(request)):
        return redir
    if not project_exists(project_id):
        return RedirectResponse("/projekte", status_code=303)
    dest_dir = db.DATA / "assets" / str(project_id)
    dest_dir.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r"[^\w.\-() ]+", "_", upload.filename or "datei")
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    dest = dest_dir / f"{stamp}-{safe}"
    with dest.open("wb") as fh:
        shutil.copyfileobj(upload.file, fh)
    with db.connect() as conn:
        conn.execute("INSERT INTO assets(project_id, kind, name, target, size, created_at) VALUES(?,?,?,?,?,?)",
                     (project_id, "datei", safe, str(dest), dest.stat().st_size, now_iso()))
        conn.commit()
    return RedirectResponse(f"/projekt/{project_id}", status_code=303)


@app.get("/asset/{asset_id}")
def asset_download(request: Request, asset_id: int):
    if (redir := guard(request)):
        return redir
    with db.connect() as conn:
        row = conn.execute("SELECT * FROM assets WHERE id = ?", (asset_id,)).fetchone()
    if not row:
        return RedirectResponse("/projekte", status_code=303)
    if row["kind"] == "link":
        return RedirectResponse(row["target"], status_code=303)
    path = Path(row["target"])
    if not path.exists():
        return RedirectResponse("/projekte", status_code=303)
    return Response(path.read_bytes(), media_type="application/octet-stream",
                    headers={"Content-Disposition": f'attachment; filename="{row["name"]}"'})


@app.get("/eingang", response_class=HTMLResponse)
def inbox_page(request: Request):
    if (redir := guard(request)):
        return redir
    with db.connect() as conn:
        rows = [dict(r) for r in conn.execute(
            "SELECT * FROM inbox WHERE status = 'neu' ORDER BY id DESC LIMIT 50")]
    return templates.TemplateResponse(request, "eingang.html", ctx(request, rows=rows))


@app.post("/inbox/{item_id}/take")
def inbox_take(request: Request, item_id: int):
    if (redir := guard(request)):
        return redir
    import json

    with db.connect() as conn:
        row = conn.execute("SELECT * FROM inbox WHERE id = ?", (item_id,)).fetchone()
        if row and row["status"] == "neu":
            try:
                sug = json.loads(row["suggestion"] or "{}")
            except ValueError:
                sug = {}
            conn.execute(
                "INSERT INTO tasks(project_id, title, due, source, created_at) VALUES(?,?,?,?,?)",
                (sug.get("projekt_id"), sug.get("titel") or row["subject"],
                 sug.get("faellig"), "mail", now_iso()))
            conn.execute("UPDATE inbox SET status = 'uebernommen' WHERE id = ?", (item_id,))
            conn.commit()
    return RedirectResponse("/eingang", status_code=303)


@app.post("/inbox/{item_id}/drop")
def inbox_drop(request: Request, item_id: int):
    if (redir := guard(request)):
        return redir
    with db.connect() as conn:
        conn.execute("UPDATE inbox SET status = 'verworfen' WHERE id = ?", (item_id,))
        conn.commit()
    return RedirectResponse("/eingang", status_code=303)


# ---------------------------------------------------------------- Routinen
@app.get("/routinen", response_class=HTMLResponse)
def routines_page(request: Request):
    if (redir := guard(request)):
        return redir
    today = date.today().isoformat()
    with db.connect() as conn:
        rows = []
        for r in conn.execute(
                "SELECT p.*, "
                "(SELECT COUNT(*) FROM tasks t WHERE t.project_id = p.id AND t.status = 'offen' "
                "   AND (t.due IS NULL OR t.due <= ?)) AS due_count, "
                "(SELECT COUNT(*) FROM tasks t WHERE t.project_id = p.id) AS steps, "
                "(SELECT COUNT(*) FROM tasks t WHERE t.project_id = p.id AND t.status = 'erledigt') AS done_steps, "
                "(SELECT COUNT(*) FROM routine_runs rr WHERE rr.project_id = p.id) AS runs, "
                "(SELECT MIN(t.due) FROM tasks t WHERE t.project_id = p.id AND t.status = 'offen' "
                "   AND t.due IS NOT NULL) AS next_due "
                "FROM projects p WHERE p.kind = 'routine' AND p.archived_at IS NULL "
                "ORDER BY p.name COLLATE NOCASE", (today,)):
            d = dict(r)
            d["due_today"] = bool(d["due_count"]) or bool(d["next_run"] and d["next_run"] <= today)
            rows.append(d)
    return templates.TemplateResponse(request, "routinen.html", ctx(request, rows=rows))


# ---------------------------------------------------------------- Gemini-Schnittstelle
GEMINI_TOKEN = os.environ.get("GEMINI_TOKEN", "")


@app.get("/api/gemini/project")
def gemini_create_project(request: Request, token: str = "", name: str = "",
                           area: str = "", goal: str = "", kind: str = "projekt"):
    """Projekt/Idee per GET anlegen — für Gemini & Co., die nur Links öffnen können.

    Aufruf: /api/gemini/project?token=...&name=Neues+Projekt&area=Business&goal=Kurzbeschreibung
    Legt standardmäßig ein Projekt an; kind=idee legt stattdessen eine Idee an.
    """
    if not GEMINI_TOKEN or token != GEMINI_TOKEN:
        raise HTTPException(403, "ungültiger oder fehlender Token")
    name = name.strip()
    if not name:
        raise HTTPException(400, "name fehlt")
    kind = kind if kind in ("projekt", "idee") else "projekt"
    slug = slugify(name)
    with db.connect() as conn:
        base, n = slug, 2
        while conn.execute("SELECT 1 FROM projects WHERE slug = ?", (slug,)).fetchone():
            slug = f"{base}-{n}"
            n += 1
        if kind == "projekt":
            next_rank = conn.execute(
                "SELECT COALESCE(MAX(rank), 0) + 1 FROM projects WHERE kind = 'projekt'").fetchone()[0]
            conn.execute(
                "INSERT INTO projects(name, slug, symbol, color, area, goal, created_at, kind, rank) "
                "VALUES(?,?,?,?,?,?,?,?,?)",
                (name, slug, "folder", "#1e6b57", area.strip(), goal.strip(), now_iso(), kind, next_rank))
        else:
            conn.execute(
                "INSERT INTO projects(name, slug, symbol, color, area, goal, created_at, kind) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (name, slug, "folder", "#1e6b57", area.strip(), goal.strip(), now_iso(), kind))
        pid = conn.execute("SELECT id FROM projects WHERE slug = ?", (slug,)).fetchone()["id"]
        conn.commit()
    db.audit("gemini.project_create", f"{kind}: {name} (id {pid})")
    return JSONResponse({"ok": True, "id": pid, "kind": kind, "name": name,
                          "url": f"https://5-222-47-5.sslip.io/projekt/{pid}"})


@app.post("/projekt/{project_id}/milestone")
def milestone_create(request: Request, project_id: int, title: str = Form(""), criterion: str = Form("")):
    """Neuen Meilenstein in einem Projekt anlegen."""
    if (redir := guard(request)):
        return redir
    title = title.strip()
    if not title or not project_exists(project_id):
        return RedirectResponse(f"/projekt/{project_id}", status_code=303)
    with db.connect() as conn:
        next_rank = conn.execute(
            "SELECT COALESCE(MAX(rank), 0) + 1 FROM milestones WHERE project_id = ?", (project_id,)).fetchone()[0]
        conn.execute(
            "INSERT INTO milestones(project_id, title, criterion, rank, created_at) VALUES(?,?,?,?,?)",
            (project_id, title, criterion.strip(), next_rank, now_iso()))
        conn.commit()
    return RedirectResponse(f"/projekt/{project_id}", status_code=303)


@app.post("/milestone/{milestone_id}/edit")
def milestone_edit(request: Request, milestone_id: int, title: str = Form(""), criterion: str = Form("")):
    """Titel/Fertigstellungskriterium eines Meilensteins ändern."""
    if (redir := guard(request)):
        return redir
    title = title.strip()
    with db.connect() as conn:
        row = conn.execute("SELECT project_id FROM milestones WHERE id = ?", (milestone_id,)).fetchone()
        if row is None:
            raise HTTPException(404)
        if title:
            conn.execute("UPDATE milestones SET title = ?, criterion = ? WHERE id = ?",
                         (title, criterion.strip(), milestone_id))
            conn.commit()
    return _back(request, f"/projekt/{row['project_id']}")


@app.post("/milestone/{milestone_id}/toggle")
def milestone_toggle(request: Request, milestone_id: int):
    """Meilenstein als abgeschlossen markieren oder wieder öffnen."""
    if (redir := guard(request)):
        return redir
    with db.connect() as conn:
        row = conn.execute("SELECT project_id, status FROM milestones WHERE id = ?", (milestone_id,)).fetchone()
        if row is None:
            raise HTTPException(404)
        done = row["status"] != "erledigt"
        conn.execute("UPDATE milestones SET status = ?, done_at = ? WHERE id = ?",
                     ("erledigt" if done else "offen", now_iso() if done else None, milestone_id))
        conn.commit()
    return _back(request, f"/projekt/{row['project_id']}")


@app.post("/milestone/{milestone_id}/delete")
def milestone_delete(request: Request, milestone_id: int):
    """Meilenstein mit allen zugehörigen Schritten löschen."""
    if (redir := guard(request)):
        return redir
    with db.connect() as conn:
        row = conn.execute("SELECT project_id, title FROM milestones WHERE id = ?", (milestone_id,)).fetchone()
        if row is None:
            raise HTTPException(404)
        conn.execute("DELETE FROM tasks WHERE milestone_id = ?", (milestone_id,))
        conn.execute("DELETE FROM milestones WHERE id = ?", (milestone_id,))
        conn.commit()
    db.audit("milestone.delete", f"{row['title']} (id {milestone_id})")
    return _back(request, f"/projekt/{row['project_id']}")


@app.post("/projekt/{project_id}/milestones/reorder")
def milestones_reorder(request: Request, project_id: int, order: str = Form("")):
    """Neue Reihenfolge der Meilensteine (kommagetrennte IDs) übernehmen."""
    if (redir := guard(request)):
        return redir
    ids = [int(x) for x in order.split(",") if x.strip().isdigit()]
    with db.connect() as conn:
        valid = {r["id"] for r in conn.execute(
            "SELECT id FROM milestones WHERE project_id = ?", (project_id,))}
        ids = [i for i in ids if i in valid]
        for pos, mid in enumerate(ids, start=1):
            conn.execute("UPDATE milestones SET rank = ? WHERE id = ?", (pos, mid))
        conn.commit()
    return JSONResponse({"ok": True, "count": len(ids)})


@app.post("/milestone/{milestone_id}/task")
def milestone_task(request: Request, milestone_id: int, title: str = Form(""), due: str = Form("")):
    """Schritt innerhalb eines Meilensteins anlegen."""
    if (redir := guard(request)):
        return redir
    with db.connect() as conn:
        row = conn.execute("SELECT project_id FROM milestones WHERE id = ?", (milestone_id,)).fetchone()
        if row is None:
            raise HTTPException(404)
        text, _, quick_due = parse_quick(title.strip())
        if text:
            next_rank = conn.execute(
                "SELECT COALESCE(MAX(rank), 0) + 1 FROM tasks WHERE milestone_id = ?", (milestone_id,)).fetchone()[0]
            conn.execute(
                "INSERT INTO tasks(project_id, milestone_id, title, due, created_at, rank) VALUES(?,?,?,?,?,?)",
                (row["project_id"], milestone_id, text, due or quick_due, now_iso(), next_rank))
            conn.commit()
    return RedirectResponse(f"/projekt/{row['project_id']}", status_code=303)


@app.post("/milestone/{milestone_id}/reorder")
def milestone_tasks_reorder(request: Request, milestone_id: int, order: str = Form("")):
    """Neue Reihenfolge der Schritte innerhalb eines Meilensteins übernehmen."""
    if (redir := guard(request)):
        return redir
    ids = [int(x) for x in order.split(",") if x.strip().isdigit()]
    with db.connect() as conn:
        valid = {r["id"] for r in conn.execute(
            "SELECT id FROM tasks WHERE milestone_id = ? AND status != 'erledigt'", (milestone_id,))}
        ids = [i for i in ids if i in valid]
        for pos, tid in enumerate(ids, start=1):
            conn.execute("UPDATE tasks SET rank = ? WHERE id = ?", (pos, tid))
        conn.commit()
    return JSONResponse({"ok": True, "count": len(ids)})


@app.post("/note/{note_id}/edit")
def note_edit(request: Request, note_id: int, title: str = Form(""), body: str = Form("")):
    """Notiz bearbeiten."""
    if (redir := guard(request)):
        return redir
    if not body.strip():
        return RedirectResponse(request.headers.get("referer", "/"), status_code=303)
    with db.connect() as conn:
        row = conn.execute("SELECT project_id FROM notes WHERE id = ?", (note_id,)).fetchone()
        if row is None:
            raise HTTPException(404)
        conn.execute("UPDATE notes SET title = ?, body = ? WHERE id = ?", (title.strip(), body.strip(), note_id))
        conn.commit()
    db.audit("note.edit", str(note_id))
    return _back(request, f"/projekt/{row['project_id']}")


@app.post("/note/{note_id}/delete")
def note_delete(request: Request, note_id: int):
    """Notiz löschen."""
    if (redir := guard(request)):
        return redir
    with db.connect() as conn:
        row = conn.execute("SELECT project_id FROM notes WHERE id = ?", (note_id,)).fetchone()
        if row is None:
            raise HTTPException(404)
        conn.execute("DELETE FROM notes WHERE id = ?", (note_id,))
        conn.commit()
    db.audit("note.delete", str(note_id))
    return _back(request, f"/projekt/{row['project_id']}")


@app.post("/routine/{project_id}/restart")
def restart_routine(request: Request, project_id: int):
    """Routine neu beginnen: alle Schritte wieder öffnen, Takt-Routinen laufen weiter."""
    if (redir := guard(request)):
        return redir
    with db.connect() as conn:
        row = conn.execute("SELECT * FROM projects WHERE id = ? AND kind = 'routine'", (project_id,)).fetchone()
        if not row:
            return RedirectResponse("/routinen", status_code=303)
        if row["cadence"]:
            run_date = row["next_run"] or date.today().isoformat()
            run_day = date.fromisoformat(run_date[:10])
            conn.execute("INSERT INTO routine_runs(project_id, run_date, done_at) VALUES(?,?,?)",
                         (project_id, run_date, now_iso()))
            conn.execute("UPDATE projects SET next_run = ?, last_done = ? WHERE id = ?",
                         (advance(row["cadence"], row["weekday"], run_day).isoformat(), now_iso(), project_id))
        conn.execute("UPDATE tasks SET status = 'offen', done_at = NULL WHERE project_id = ?", (project_id,))
        conn.commit()
    db.audit("routine_restart", str(project_id))
    return RedirectResponse(request.headers.get("referer", "/routinen"), status_code=303)


@app.post("/routine/{project_id}/complete")
def complete_routine(request: Request, project_id: int):
    if (redir := guard(request)):
        return redir
    with db.connect() as conn:
        row = conn.execute("SELECT * FROM projects WHERE id = ? AND kind = 'routine'", (project_id,)).fetchone()
        if not row:
            return RedirectResponse("/routinen", status_code=303)
        run_date = row["next_run"] or date.today().isoformat()
        run_day = date.fromisoformat(run_date[:10])
        conn.execute("INSERT INTO routine_runs(project_id, run_date, done_at) VALUES(?,?,?)",
                     (project_id, run_date, now_iso()))
        conn.execute("UPDATE projects SET next_run = ?, last_done = ? WHERE id = ?",
                     (advance(row["cadence"], row["weekday"], run_day).isoformat(), now_iso(), project_id))
        conn.execute("UPDATE tasks SET status = 'offen', done_at = NULL WHERE project_id = ?", (project_id,))
        conn.commit()
    db.audit("routine_done", str(project_id))
    return RedirectResponse(request.headers.get("referer", "/routinen"), status_code=303)


# ---------------------------------------------------------------- Ideen
@app.get("/ideen", response_class=HTMLResponse)
def ideas_page(request: Request):
    if (redir := guard(request)):
        return redir
    with db.connect() as conn:
        rows = [dict(r) for r in conn.execute(
            "SELECT * FROM projects WHERE kind = 'idee' AND archived_at IS NULL ORDER BY id DESC")]
    return templates.TemplateResponse(request, "ideen.html", ctx(request, rows=rows))


@app.post("/ideen")
def idea_create(request: Request, name: str = Form(""), area: str = Form(""), goal: str = Form("")):
    if (redir := guard(request)):
        return redir
    name = name.strip()
    if name:
        with db.connect() as conn:
            base = slugify(name)
            slug, n = base, 2
            while conn.execute("SELECT 1 FROM projects WHERE slug = ?", (slug,)).fetchone():
                slug = f"{base}-{n}"
                n += 1
            conn.execute(
                "INSERT INTO projects(name, slug, symbol, color, area, goal, created_at, kind) "
                "VALUES(?,?,?,?,?,?,?,'idee')",
                (name, slug, "star", "#5b4a8a", area.strip(), goal.strip(), now_iso()))
            conn.commit()
    return RedirectResponse("/ideen", status_code=303)


@app.post("/ideen/{project_id}/promote")
def idea_promote(request: Request, project_id: int):
    if (redir := guard(request)):
        return redir
    with db.connect() as conn:
        conn.execute("UPDATE projects SET kind = 'projekt' WHERE id = ? AND kind = 'idee'", (project_id,))
        conn.commit()
    return RedirectResponse(f"/projekt/{project_id}", status_code=303)


# ---------------------------------------------------------------- Listen
@app.get("/listen", response_class=HTMLResponse)
def lists_page(request: Request):
    if (redir := guard(request)):
        return redir
    with db.connect() as conn:
        rows = [dict(r) for r in conn.execute(
            "SELECT * FROM projects WHERE kind = 'liste' AND archived_at IS NULL ORDER BY name COLLATE NOCASE")]
        for r in rows:
            r["items"] = [dict(t) for t in conn.execute(
                "SELECT * FROM tasks WHERE project_id = ? "
                "ORDER BY CASE WHEN status = 'erledigt' THEN 1 ELSE 0 END, COALESCE(rank, 999999), id", (r["id"],))]
            r["open_items"] = sum(1 for t in r["items"] if t["status"] == "offen")
    return templates.TemplateResponse(request, "listen.html", ctx(request, rows=rows))
