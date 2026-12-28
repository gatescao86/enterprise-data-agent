"""The SQLite database: one file, shared by conversations and projects.

The file sits in workspace/ (ignored by git), next to the conversation folders.
Every call opens its own connection: sqlite3 connections must not be shared
between threads, and opening one is cheap.
"""

import sqlite3

from data_agent import workspace

SCHEMA = """
CREATE TABLE IF NOT EXISTS conversations (
    id         TEXT PRIMARY KEY,
    created    REAL NOT NULL,
    history    TEXT NOT NULL,       -- JSON: what Claude sees
    turns      TEXT NOT NULL,       -- JSON: what the page shows
    project_id TEXT,                -- NULL for a chat outside any project
    industry   TEXT                 -- an id from industries.yaml, or NULL
);

CREATE TABLE IF NOT EXISTS projects (
    id           TEXT PRIMARY KEY,
    name         TEXT NOT NULL,
    instructions TEXT NOT NULL DEFAULT '',
    created      REAL NOT NULL,
    industry     TEXT                -- an id from industries.yaml, or NULL
);

-- One row per file in workspace/projects/<id>/files/: what the file is, so a
-- later chat knows more than its name.
CREATE TABLE IF NOT EXISTS project_files (
    project_id          TEXT NOT NULL,
    name                TEXT NOT NULL,
    kind                TEXT NOT NULL,            -- 'upload' or 'artifact'
    description         TEXT NOT NULL DEFAULT '',
    source_conversation TEXT,                     -- the chat that made an artifact
    created             REAL NOT NULL,
    PRIMARY KEY (project_id, name)
);

-- Changes the agent proposed to a document, waiting for the user to accept
-- or reject them (see documents.py). Kept here, out of the sandbox's reach.
CREATE TABLE IF NOT EXISTS proposals (
    id              TEXT PRIMARY KEY,
    conversation_id TEXT NOT NULL,
    path            TEXT NOT NULL,              -- outputs/x.md or project/x.md
    base_text       TEXT NOT NULL,              -- the document when proposed
    proposed_text   TEXT NOT NULL,
    status          TEXT NOT NULL,              -- 'pending', 'resolved', 'discarded'
    edits           INTEGER NOT NULL DEFAULT 0, -- how many edits went into it
    created         REAL NOT NULL,
    kind            TEXT NOT NULL DEFAULT 'document' -- or 'sheet' (sheets.py)
);

-- Workflows that run again on their own (see schedules.py).
CREATE TABLE IF NOT EXISTS schedules (
    id                TEXT PRIMARY KEY,
    project_id        TEXT NOT NULL,     -- each run is a new chat in this project
    industry          TEXT NOT NULL,
    workflow_id       TEXT NOT NULL,
    inputs            TEXT NOT NULL,     -- JSON: the workflow's inputs
    frequency         TEXT NOT NULL,     -- 'daily', 'weekly', 'monthly', 'quarterly'
    weekday           INTEGER,           -- 0 = Monday (weekly)
    day               INTEGER,           -- 1-31 (monthly, quarterly; a shorter month: its last day)
    time              TEXT NOT NULL,     -- 'HH:MM' in timezone
    timezone          TEXT NOT NULL,     -- IANA name, e.g. 'America/New_York'
    enabled           INTEGER NOT NULL DEFAULT 1,
    next_run          REAL NOT NULL,     -- seconds since 1970 (UTC)
    last_run          REAL,
    last_status       TEXT,              -- 'running', 'ok', 'failed'
    last_conversation TEXT,              -- the chat the last run made
    created           REAL NOT NULL
);
"""


# A function, not a constant path, so tests that move workspace.ROOT move it too.
def connect() -> sqlite3.Connection:
    workspace.ROOT.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(workspace.ROOT / "conversations.sqlite")
    db.executescript(SCHEMA)
    migrate(db)
    return db


def migrate(db: sqlite3.Connection) -> None:
    """Bring a database made by an older version up to date.

    CREATE TABLE IF NOT EXISTS skips a table that already exists, so a column
    added later must be added here for databases that have the old table.
    """
    columns = [row[1] for row in db.execute("PRAGMA table_info(conversations)")]
    if "project_id" not in columns:
        db.execute("ALTER TABLE conversations ADD COLUMN project_id TEXT")
    if "industry" not in columns:
        db.execute("ALTER TABLE conversations ADD COLUMN industry TEXT")
    columns = [row[1] for row in db.execute("PRAGMA table_info(projects)")]
    if "industry" not in columns:
        db.execute("ALTER TABLE projects ADD COLUMN industry TEXT")
    columns = [row[1] for row in db.execute("PRAGMA table_info(proposals)")]
    if "kind" not in columns:
        db.execute("ALTER TABLE proposals ADD COLUMN kind TEXT NOT NULL DEFAULT 'document'")
