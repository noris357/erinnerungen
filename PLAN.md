# Erinnerungs- & Projekt-App — Plan

Stand: 29.11.2026 · Status: **Plan, keine Umsetzung** · Entscheidungen vom 29.11. eingearbeitet

Ersetzt den älteren Entwurf unter `/root/projects/projekt-app/PLAN.md`
(dort waren Concept-Board, Zeitplan und Kalender-Sync im Kernumfang — hier sind
sie Ausbaustufen).

## 1. Ziel

Browser-App für Projekte und To-dos, Erinnerungen, automatisch befüllt aus
Gmail. Selbst gehostet auf diesem Hetzner-Server, Code im eigenen GitHub-Repo.

Festgelegt:
- **Zugang:** nur du (ein Benutzerkonto), kein Mehrbenutzer-Modell.
- **Domain:** keine vorhanden → Zugriff über **Tailscale**, nicht öffentlich.
- **Mail:** Vorschläge, die du bestätigst. Kein Autopilot.
- **Repo:** neues, eigenes Repo unter `noris357` (wie `kinoprogramm`), privat.

## 2. Ist-Zustand (gemessen)

- Ubuntu, 1 vCPU, 927 MB RAM, davon ~450 MB frei (Hermes: ~480 MB RSS)
- Disk 6,3 GB frei von 19 GB · Python 3.14.9, `uv`, Node 26 vorhanden
- **kein** Docker, nginx, Caddy, Tailscale installiert; Ports 80/443/8100 frei
- Öffentliche IP 5.222.47.5 · Gmail-OAuth-Token (`~/.hermes/google_token.json`, Scope `email`)
- iCloud-CalDAV-Zugang vorhanden (`~/.hermes/icloud`)

Konsequenz: alles, was dauerhaft läuft, bleibt unter ~120 MB RSS. Kein
Node-Build auf der Kiste, keine zweite Datenbank.

## 3. Architektur

| Schicht | Wahl |
|---|---|
| Sprache | Python 3.14 (uv-venv) |
| Web | FastAPI + Jinja2 + htmx + wenig Vanilla-JS |
| DB | SQLite (WAL), Backup per `sqlite3 .backup` |
| Prozess | uvicorn, 1 Worker, systemd `erinnerungen.service`, 127.0.0.1:8100 |
| Zugang | **Tailscale** auf Server + deinen Geräten, `tailscale serve` für HTTPS |
| Jobs | APScheduler im App-Prozess (Mail-Poll, Erinnerungen) |
| Push | Telegram-Bot der App · dazu ICS-Feed `/calendar.ics` für Apple Kalender |

Verworfen: React/Next (Build-RAM, Laufzeit), Postgres, Docker, reines SPA.

**Fallback ohne Tailscale:** DuckDNS-Subdomain auf 5.222.47.5 + Caddy mit
Let's Encrypt. Nur falls du Tailscale nicht willst — mehr Angriffsfläche.

## 4. Datenmodell

- `projects` — id, name, ziel, status (idee/aktiv/pausiert/fertig), bereich, deadline, farbe, archiviert_am
- `tasks` — id, project_id (nullbar), titel, notizen, status (offen/doing/erledigt), prio, faellig, erinnern_am, tags, parent_id, quelle (manuell/mail/hermes), erstellt, erledigt
- `inbox` — id, gmail_id, thread_id, von, betreff, auszug, vorschlag_json, status (neu/uebernommen/verworfen), erstellt
- `rules` — Absender-/Muster-Whitelist und -Blacklist für den Mailfilter
- `audit` — was/wann/woher (inkl. „aus Mail X erzeugt")

Später (Stufe 6): `board_nodes`, `board_edges`, `phases`, `milestones`, `calendar_links`.

## 5. Mail → To-do

Dreistufig, Ergebnis ist immer ein Vorschlag:

1. **Filter** (deterministisch): `newer_than:7d`, Absender-Regeln, Betreffmuster
   (Rechnung, Bestellung, Zahlungserinnerung, Frist, Termin), Rausch-Absender raus.
   Pagination über `nextPageToken`, ID-Cache, 60-s-Pause bei Gmail-403-Quota.
2. **Extraktion:** Regex für Datum/Betrag/Nummer; nur bei Unklarheit ein
   LLM-Pass (DeepSeek, ~0,0002 $/Mail) mit striktem JSON-Schema
   `{titel, faellig, projekt_vorschlag, confidence}`. Keine erfundenen Daten.
3. **Inbox in der App** → ein Klick = Aufgabe, ein Klick = verwerfen. Später
   optional Auto-Anlage für Whitelist-Absender (Vinted, DHL, Banken …).

Der LLM-Pass läuft als Hermes-Cron (bestehende DeepSeek-Anbindung), nicht im
App-Prozess — die App bleibt schlank und braucht keinen API-Key.

## 6. Oberfläche

- **Heute** (Startseite): überfällig, heute, diese Woche; Schnell-Eingabe
  (`#projekt`, `!morgen`).
- **Projekte:** Liste + Detail mit Aufgaben, Notizen, verknüpften Mails.
- **Inbox:** Mail-Vorschläge.
- **Suche** über alle Felder (SQLite FTS5), Tastatur-Shortcuts, mobil nutzbar.

## 7. Stufen

| Stufe | Inhalt | Aufwand |
|---|---|---|
| 0 | Repo, uv-venv, FastAPI-Gerüst, Schema, Login (argon2 + Session), systemd, Tailscale-Serve | ½ Sitzung |
| 1 | Projekte, Aufgaben, Heute-Ansicht, Filter, Suche, Schnell-Eingabe | 1 Sitzung |
| 2 | Erinnerungs-Job (5 min) + Telegram-Push + ICS-Feed | ½ Sitzung |
| 3 | Gmail-Sync, Regelfilter, Vorschlags-Inbox, Übernehmen per Klick | 1 Sitzung |
| 4 | LLM-Extraktion im Hermes-Cron, Whitelist-Regeln, Export JSON/CSV | ½–1 Sitzung |
| 5 | Feinschliff: Dark Theme, Backup-Cron, `/healthz` + Telegram-Alarm bei Fehler, Doku | ½ Sitzung |
| 6 | optional: Concept-Board (freie Fläche), Zeitplan/Gantt, iCloud-Kalender-Brücke | je 1–2 Sitzungen |

Reihenfolge: Nutzen früh, Risiko spät. Kalender-Sync bleibt zuletzt, weil
iCloud-CalDAV zickig ist.

## 8. Betrieb & Sicherheit

- App bindet nur auf 127.0.0.1; erreichbar ausschließlich im Tailnet. Keine
  offenen Ports außer 22. Kein Let's-Encrypt-Zwang.
- Login: ein Konto, argon2, HttpOnly-Session-Cookie, Rate-Limit. Optional TOTP.
- Interner Token für Hermes → App (`/api/inbox`), nur über localhost.
- Backup: täglich 03:30 `sqlite3 .backup` nach `/root/backups/erinnerungen`,
  14 Tage Rollierung.
- Monitoring: `/healthz` + Hermes-Cron, der sich nur bei Fehler meldet.

## 9. Risiken

- **RAM** ist der Engpass: App ~90 MB, Hermes ~480 MB → passt, aber nichts
  Schweres daneben.
- **Tailscale auf dem Handy** muss einmal eingerichtet werden; ohne das kein
  Zugriff von unterwegs.
- **Mail-Erkennung** wird nie 100 % → Vorschlags-Prinzip, Fehlgriff = ein Klick.
- **Backups auf derselben Maschine sind kein Backup** — Offsite optional in Stufe 5.
- **Siri** schreibt weiter in Apple Reminders; Brücke per Kurzbefehl wäre ein
  späterer Zusatz.

## 10. Erster Schritt nach Go

Stufe 0 in einer Sitzung: venv, Gerüst, Schema, Login, systemd, Tailscale —
danach bekommst du den Link und loggst dich einmal ein. Vorher Snapshot der
Kiste, damit nichts Bestehendes angefasst wird.
