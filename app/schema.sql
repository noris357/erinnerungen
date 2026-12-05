PRAGMA journal_mode=WAL;

CREATE TABLE IF NOT EXISTS meta (
  key TEXT PRIMARY KEY,
  value TEXT
);

CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY CHECK (id = 1),
  password_hash TEXT NOT NULL,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS projects (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL,
  slug TEXT NOT NULL UNIQUE,
  symbol TEXT NOT NULL DEFAULT 'folder',
  color TEXT NOT NULL DEFAULT '#1e6b57',
  kind TEXT NOT NULL DEFAULT 'projekt',        -- projekt | routine | idee | liste
  rank INTEGER,                                -- manuelle Priorität (1 = oben)
  status TEXT NOT NULL DEFAULT 'aktiv',
  area TEXT DEFAULT '',
  goal TEXT DEFAULT '',
  due TEXT,
  archived_at TEXT,
  created_at TEXT NOT NULL,
  -- nur für kind = 'routine'
  cadence TEXT,          -- taeglich | woechentlich | monatlich
  weekday INTEGER,       -- 0 = Montag … 6 = Sonntag
  time TEXT,             -- '09:00'
  next_run TEXT,
  last_done TEXT
);

CREATE TABLE IF NOT EXISTS routine_runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  run_date TEXT NOT NULL,
  done_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS milestones (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  title TEXT NOT NULL,
  criterion TEXT DEFAULT '',                 -- Fertigstellungskriterium
  status TEXT NOT NULL DEFAULT 'offen',      -- offen | erledigt
  rank INTEGER,
  created_at TEXT NOT NULL,
  done_at TEXT
);

CREATE TABLE IF NOT EXISTS tasks (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  project_id INTEGER REFERENCES projects(id) ON DELETE SET NULL,
  milestone_id INTEGER REFERENCES milestones(id) ON DELETE SET NULL,
  title TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'offen',      -- offen | erledigt
  prio TEXT NOT NULL DEFAULT '',             -- '' | mid | hi
  due TEXT,
  source TEXT NOT NULL DEFAULT 'manuell',    -- manuell | mail | hermes
  created_at TEXT NOT NULL,
  done_at TEXT,
  notes TEXT,
  recur_unit TEXT,                           -- day | week | month | year
  recur_n INTEGER,
  last_done TEXT,
  rank INTEGER                               -- manuelle Reihenfolge im Projekt
);

CREATE TABLE IF NOT EXISTS notes (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  title TEXT DEFAULT '',
  body TEXT NOT NULL,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS assets (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  kind TEXT NOT NULL,                        -- datei | link
  name TEXT NOT NULL,
  target TEXT NOT NULL,                      -- Pfad oder URL
  size INTEGER DEFAULT 0,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS inbox (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  gmail_id TEXT UNIQUE,
  sender TEXT,
  subject TEXT,
  snippet TEXT,
  suggestion TEXT,                           -- JSON
  status TEXT NOT NULL DEFAULT 'neu',        -- neu | uebernommen | verworfen
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  action TEXT NOT NULL,
  detail TEXT,
  created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status, due);
CREATE INDEX IF NOT EXISTS idx_tasks_project ON tasks(project_id);
CREATE INDEX IF NOT EXISTS idx_routine_runs ON routine_runs(project_id, run_date);
