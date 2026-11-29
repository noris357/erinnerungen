# Erinnerungs- & Projekt-App — Plan

Stand: 29.11.2026 · Status: **Plan, keine Umsetzung** · Entscheidungen vom 29.11. eingearbeitet

Ersetzt den älteren Entwurf unter `/root/projects/projekt-app/PLAN.md`
(dort waren Concept-Board, Zeitplan und Kalender-Sync im Kernumfang — hier sind
sie Ausbaustufen).

## 1. Ziel

Browser-App für Projekte und To-dos, Erinnerungen, automatisch befüllt aus
Gmail. Selbst gehostet auf diesem Hetzner-Server, Code im eigenen GitHub-Repo.

Festgelegt:
- **Zugang:** kein Login. Die App ist offen im Netz (Entscheidung vom 29.11.),
  Absicherung nur über TLS und `X-Robots-Tag: noindex`. Login bleibt als
  Schalter im Code (`APP_AUTH=1`), ist aber aus.
- **Domain:** keine vorhanden, **kein Konto-Dienst** (kein Tailscale) →
  öffentlich über `5-222-47-5.sslip.io` mit Caddy + Let's Encrypt, Passwort-Login.
- **Mail:** Vorschläge, die du bestätigst. Kein Autopilot.
- **Erinnerungen:** nur in der App (Heute-Ansicht) + ICS-Feed für den Apple
  Kalender. **Kein Telegram-Push.**
- **Repo:** öffentlich unter `noris357/erinnerungen` (wie `kinoprogramm`).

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
| Zugang | Caddy + `5-222-47-5.sslip.io` (Let's Encrypt, ohne Konto), App auf 127.0.0.1:8100 |
| Jobs | APScheduler im App-Prozess (Mail-Poll, Erinnerungen) |
| Erinnerung | nur In-App (Heute-Ansicht) + ICS-Feed `/calendar.ics` für Apple Kalender |

Verworfen: React/Next (Build-RAM, Laufzeit), Postgres, Docker, reines SPA.

**Warum sslip.io:** Wildcard-DNS-Dienst, der eine IP in einen Hostnamen
übersetzt — hier `5-222-47-5.sslip.io` → 5.222.47.5 (geprüft, löst auf).
Steht auf der Public-Suffix-Liste, deshalb darf Let's Encrypt dafür ein
Zertifikat ausstellen. Kein Konto, kein Registrar, echte TLS-Verschlüsselung.
**Fällt der Dienst weg:** Caddy auf `tls internal` umstellen (eigenes
Zertifikat, Browser-Warnung einmal pro Gerät) — Zugang bleibt bestehen.

## 4. Datenmodell

- `projects` — id, name, **symbol** (Icon-Schlüssel), ziel, status (idee/aktiv/pausiert/fertig), bereich, deadline, farbe, archiviert_am
- `tasks` — id, project_id (nullbar), titel, notizen, status (offen/doing/erledigt), prio, faellig, erinnern_am, tags, parent_id, quelle (manuell/mail/hermes), erstellt, erledigt
- `notes` — id, project_id, titel, text, erstellt  *(freie Notizen je Projekt)*
- `assets` — id, project_id, typ (datei|link), name, pfad_oder_url, groesse, erstellt  *(gespeicherte Dateien und Links)*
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
- **Projekte:** Liste mit Fortschritt und offenen Punkten, jedes Projekt mit eigenem
  **Symbol** (Icon im farbigen Feld, auswählbar beim Anlegen).
- **Projektseite:** Kopf mit Symbol, Name, Status, Bereich, Frist und Fortschritt;
  links Aufgaben (mit Eingabefeld), Notizen, verknüpfte Mails; rechts
  „Gespeichert" mit **Dateien und Links** plus „+ Datei / + Link / + Notiz".
  Das ist der Ort, an dem Sachen zu einem Projekt abgelegt werden.
- **Inbox:** Mail-Vorschläge.
- **Suche** über alle Felder (SQLite FTS5), Tastatur-Shortcuts, mobil nutzbar.

## 7. Stufen

| Stufe | Inhalt | Aufwand |
|---|---|---|
| 0 | Repo, uv-venv, FastAPI-Gerüst, Schema, Login (argon2 + Session), systemd, Caddy + sslip.io | ½ Sitzung |
| 1 | Projekte (mit Symbol), Projektseite mit Aufgaben/Notizen/Dateien/Links, Heute-Ansicht, Filter, Suche, Schnell-Eingabe | 1–2 Sitzungen |
| 2 | Erinnerungs-Job (5 min) + ICS-Feed für Apple Kalender | ½ Sitzung |
| 3 | Gmail-Sync, Regelfilter, Vorschlags-Inbox, Übernehmen per Klick | 1 Sitzung |
| 4 | LLM-Extraktion im Hermes-Cron, Whitelist-Regeln, Export JSON/CSV | ½–1 Sitzung |
| 5 | Feinschliff: Dark Theme, Backup-Cron, `/healthz` + Fehler-Log, Doku | ½ Sitzung |
| 6 | optional: Concept-Board (freie Fläche), Zeitplan/Gantt, iCloud-Kalender-Brücke | je 1–2 Sitzungen |

Reihenfolge: Nutzen früh, Risiko spät. Kalender-Sync bleibt zuletzt, weil
iCloud-CalDAV zickig ist.

## 8. Betrieb & Sicherheit

- App bindet nur auf 127.0.0.1:8100; Caddy macht 80/443 auf, TLS per
  Let's Encrypt für `5-222-47-5.sslip.io`. SSH (22) bleibt der Verwaltungszugang.
- Login: ein Konto, argon2, HttpOnly-Session-Cookie, Rate-Limit, optional TOTP.
  Weil die App im offenen Netz steht, ist ein starkes Passwort Pflicht.
- Interner Token für Hermes → App (`/api/inbox`), nur über localhost.
- Backup: täglich 03:30 `sqlite3 .backup` nach `/root/backups/erinnerungen`,
  14 Tage Rollierung.
- Monitoring: `/healthz` + Logdatei; Fehler schreibe ich in den Hermes-Report,
  keinen eigenen Alarm-Kanal.

## 9. Risiken

- **RAM** ist der Engpass: App ~90 MB, Hermes ~480 MB → passt, aber nichts
  Schweres daneben.
- **Offener Zugang:** Wer die URL kennt oder errät, kann alles lesen und
  ändern. Bewusste Entscheidung; Rückweg ist `APP_AUTH=1` plus Setup-Link.
  Backups sind deshalb wichtiger als bei einer geschützten App.
- **sslip.io** ist ein fremder DNS-Dienst: fällt er aus, greift der Rückfall
  auf `tls internal` (Zertifikatswarnung) oder der Zugriff per IP.
- **Mail-Erkennung** wird nie 100 % → Vorschlags-Prinzip, Fehlgriff = ein Klick.
- **Backups auf derselben Maschine sind kein Backup** — Offsite optional in Stufe 5.
- **Siri** schreibt weiter in Apple Reminders; Brücke per Kurzbefehl wäre ein
  späterer Zusatz.

## 10. Erster Schritt nach Go

Stufe 0 in einer Sitzung: venv, Gerüst, Schema, Login, systemd, Tailscale —
danach bekommst du den Link und loggst dich einmal ein. Vorher Snapshot der
Kiste, damit nichts Bestehendes angefasst wird.
