"""Erinnerungen — Projekt- und Aufgaben-App (Stufe 0/1)."""
from __future__ import annotations

import os
import re
import shutil
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from fastapi import FastAPI, File, Form, Request, UploadFile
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
            "FROM projects p WHERE p.archived_at IS NULL ORDER BY p.name COLLATE NOCASE")]
    base = {
        "request": request,
        "projects": projects,
        "ICONS": ICONS,
        "ICON_NAMES": ICON_NAMES,
        "COLORS": COLORS,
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
            "WHERE t.status = 'offen' ORDER BY (t.due IS NULL), t.due, t.id")]
    overdue = [r for r in rows if r["due"] and r["due"] < today]
    due_today = [r for r in rows if r["due"] == today]
    week = [r for r in rows if r["due"] and today < r["due"] <= week_end]
    later = [r for r in rows if r["due"] and r["due"] > week_end]
    nodate = [r for r in rows if not r["due"]]
    return templates.TemplateResponse(request, "heute.html", ctx(
        request, groups=[("Überfällig", "over", overdue), ("Heute", "today", due_today),
                         ("Diese Woche", "", week), ("Später", "", later), ("Ohne Datum", "", nodate)],
        total=len(rows)))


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


@app.post("/tasks/{task_id}/toggle")
def toggle_task(request: Request, task_id: int):
    if (redir := guard(request)):
        return redir
    with db.connect() as conn:
        row = conn.execute("SELECT status FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if row:
            done = row["status"] != "erledigt"
            conn.execute("UPDATE tasks SET status = ?, done_at = ? WHERE id = ?",
                         ("erledigt" if done else "offen", now_iso() if done else None, task_id))
            conn.commit()
    return RedirectResponse(request.headers.get("referer", "/"), status_code=303)


@app.get("/projekte", response_class=HTMLResponse)
def projects_page(request: Request):
    if (redir := guard(request)):
        return redir
    with db.connect() as conn:
        rows = [dict(r) for r in conn.execute(
            "SELECT p.*, "
            "(SELECT COUNT(*) FROM tasks t WHERE t.project_id = p.id AND t.status='offen') AS open_tasks, "
            "(SELECT COUNT(*) FROM tasks t WHERE t.project_id = p.id) AS all_tasks "
            "FROM projects p WHERE p.archived_at IS NULL ORDER BY p.name COLLATE NOCASE")]
    return templates.TemplateResponse(request, "projekte.html", ctx(request, rows=rows))


@app.post("/projekte")
def create_project(request: Request, name: str = Form(""), symbol: str = Form("folder"),
                   color: str = Form("#1e6b57"), area: str = Form(""), due: str = Form("")):
    if (redir := guard(request)):
        return redir
    name = name.strip()
    if not name:
        return RedirectResponse("/projekte", status_code=303)
    slug = slugify(name)
    with db.connect() as conn:
        n = 2
        base = slug
        while conn.execute("SELECT 1 FROM projects WHERE slug = ?", (slug,)).fetchone():
            slug = f"{base}-{n}"
            n += 1
        conn.execute(
            "INSERT INTO projects(name, slug, symbol, color, area, due, created_at) VALUES(?,?,?,?,?,?,?)",
            (name, slug, symbol if symbol in ICONS else "folder", color, area.strip(), due or None, now_iso()))
        conn.commit()
    db.audit("project_create", name)
    return RedirectResponse("/projekte", status_code=303)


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
            "SELECT * FROM tasks WHERE project_id = ? ORDER BY status, (due IS NULL), due, id", (project_id,))]
        notes = [dict(r) for r in conn.execute(
            "SELECT * FROM notes WHERE project_id = ? ORDER BY id DESC", (project_id,))]
        assets = [dict(r) for r in conn.execute(
            "SELECT * FROM assets WHERE project_id = ? ORDER BY id DESC", (project_id,))]
    done = sum(1 for t in tasks if t["status"] == "erledigt")
    pct = round(100 * done / len(tasks)) if tasks else 0
    return templates.TemplateResponse(request, "projekt.html", ctx(
        request, p=p, tasks=tasks, notes=notes, assets=assets, pct=pct,
        open_count=len(tasks) - done))


@app.post("/projekt/{project_id}/task")
def project_task(request: Request, project_id: int, title: str = Form(""), due: str = Form("")):
    if (redir := guard(request)):
        return redir
    if not project_exists(project_id):
        return RedirectResponse("/projekte", status_code=303)
    text, _, quick_due = parse_quick(title.strip())
    if not text:
        return RedirectResponse(f"/projekt/{project_id}", status_code=303)
    with db.connect() as conn:
        conn.execute("INSERT INTO tasks(project_id, title, due, created_at) VALUES(?,?,?,?)",
                     (project_id, text, due or quick_due, now_iso()))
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
