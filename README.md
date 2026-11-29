# Erinnerungen — Projekt- & To-do-App

Selbst gehostete Web-App für Projekte, Aufgaben und Erinnerungen, mit
Vorschlägen aus Gmail.

Status: **Stufe 1 live** auf https://5-222-47-5.sslip.io — vier Arten
(Projekt, Routine, Idee, Liste), Projektseiten mit Notizen, Dateien und Links.
Plan in [PLAN.md](PLAN.md), Entwurfs-Mockups `entwurf.html` / `entwurf-v2.html`.

## Aufbau der App

- **Heute** — fällige Routinen mit ihren Schritten, dann überfällig / heute / diese Woche
- **Routinen** — wiederkehrende Abläufe (Takt, Wochentag, Uhrzeit); „Lauf abschließen" setzt die Schritte zurück und plant den nächsten Termin
- **Projekte** — Filter nach Bereich, Fortschritt, Projektseite mit Aufgaben, Notizen, Dateien/Links
- **Ideen** — Ein-Satz-Vorrat, ein Klick macht daraus ein Projekt
- **Listen** — Einkauf, Geschenkideen & Co., nur zum Abhaken
- **Eingang** — Platzhalter für die Mail-Vorschläge (Stufe 3)

## Eckpunkte

- FastAPI + SQLite + Jinja2, öffentlich über Caddy + sslip.io (TLS)
- **Kein Login** (bewusst): `APP_AUTH=0` in der systemd-Unit. Mit `APP_AUTH=1` greift wieder Passwort + Setup-Link.
- Mail-Vorschläge werden bestätigt, nichts wird automatisch angelegt (Stufe 3, noch nicht gebaut)
- Läuft auf dem eigenen Hetzner-Server, App bindet nur an 127.0.0.1:8100

## Betrieb

- Code: `app/` (FastAPI, Jinja2-Templates, `static/style.css`)
- Daten: `data/app.db` (SQLite, **nicht** im Git — siehe `.gitignore`)
- Dienst: `systemctl status erinnerungen.service` · Caddy: `systemctl status caddy`
- Deploy-Dateien: `deploy/erinnerungen.service`, `deploy/Caddyfile`, `deploy/backup.sh`
- Backup: täglich 03:30 per Cron (`/etc/cron.d/erinnerungen`) nach `/root/backups/erinnerungen`, 14 Tage Rollierung

## Lokale Entwicklung

```
cd app
uv venv ../.venv --python 3.14
uv pip install -q --python ../.venv/bin/python fastapi uvicorn jinja2 python-multipart itsdangerous argon2-cffi
APP_SECURE_COOKIE=0 ../.venv/bin/python -m uvicorn main:app --reload --port 8100
```

## Nächster Schritt

Stufe 2: Erinnerungs-Job + ICS-Feed für den Apple Kalender.
