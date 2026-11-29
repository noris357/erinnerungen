# Erinnerungen — Projekt- & To-do-App

Selbst gehostete Web-App für Projekte, Aufgaben und Erinnerungen, mit
Vorschlägen aus Gmail.

Status: **Planung** — noch kein Code. Der Plan steht in [PLAN.md](PLAN.md).

## Eckpunkte

- FastAPI + SQLite + htmx, ein Benutzer, Zugriff über Tailscale
- Mail-Vorschläge werden bestätigt, nichts wird automatisch angelegt
- Läuft auf dem eigenen Hetzner-Server, App bindet nur an 127.0.0.1:8100

## Nächster Schritt

Stufe 0: Gerüst, Schema, Login, systemd-Unit, Tailscale-Serve.
