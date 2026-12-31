"""The SQLite database (workspace/conversations.sqlite).

Each call opens its own connection: sqlite3 connections are not thread-safe.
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
    industry   TEXT,                -- an id from industries.yaml, or NULL
    title      TEXT,                -- set by a rename; NULL: from the first question
    disabled_sources TEXT NOT NULL DEFAULT '[]', -- JSON: data_sources.yaml ids turned off
    owner_id   TEXT NOT NULL DEFAULT 'local'      -- users.id ('local' without sign-in)
);

CREATE TABLE IF NOT EXISTS projects (
    id           TEXT PRIMARY KEY,
    name         TEXT NOT NULL,
    instructions TEXT NOT NULL DEFAULT '',
    created      REAL NOT NULL,
    industry     TEXT,               -- an id from industries.yaml, or NULL
    workflow     TEXT,               -- the skill that made it, or NULL
    owner_id     TEXT NOT NULL DEFAULT 'local', -- users.id ('local' without sign-in)
    demo         INTEGER NOT NULL DEFAULT 0     -- 1: readable by every user (hosted demo)
);

-- Signed-in users (hosted mode only; see auth.py).
CREATE TABLE IF NOT EXISTS users (
    id          TEXT PRIMARY KEY,
    provider    TEXT NOT NULL,       -- 'google' or 'github'
    provider_id TEXT NOT NULL,       -- the provider's id for the account
    email       TEXT NOT NULL,
    name        TEXT NOT NULL,
    role        TEXT NOT NULL,       -- 'owner' (OWNER_EMAILS) or 'trial'
    created     REAL NOT NULL,
    last_seen   REAL NOT NULL,
    UNIQUE (provider, provider_id)
);

-- One row per agent run: what it used (see usage.py). Totals are sums of these.
CREATE TABLE IF NOT EXISTS usage_runs (
    id                 TEXT PRIMARY KEY,
    user_id            TEXT NOT NULL,
    conversation_id    TEXT NOT NULL,
    kind               TEXT NOT NULL,     -- 'message' or 'scheduled'
    status             TEXT NOT NULL,     -- 'running', 'done', 'failed', 'abandoned'
    day                TEXT NOT NULL,     -- UTC date it started, YYYY-MM-DD
    reserved_cost      REAL NOT NULL DEFAULT 0,  -- held while running (hosted mode)
    input_tokens       INTEGER NOT NULL DEFAULT 0,
    cache_read_tokens  INTEGER NOT NULL DEFAULT 0,
    cache_write_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens      INTEGER NOT NULL DEFAULT 0,
    llm_calls          INTEGER NOT NULL DEFAULT 0,
    cost_usd           REAL NOT NULL DEFAULT 0,  -- estimated from usage_limits' prices
    sql_queries        INTEGER NOT NULL DEFAULT 0,
    sql_seconds        REAL NOT NULL DEFAULT 0,
    est_credits        REAL NOT NULL DEFAULT 0,  -- estimated Snowflake credits
    sandbox_runs       INTEGER NOT NULL DEFAULT 0,
    stop_reason        TEXT,              -- the per-run budget that ran out, if any
    refunded           INTEGER NOT NULL DEFAULT 0, -- 1: not counted toward the user's runs
    started            REAL NOT NULL,
    ended              REAL
);
CREATE INDEX IF NOT EXISTS usage_runs_day ON usage_runs (day);
CREATE INDEX IF NOT EXISTS usage_runs_user ON usage_runs (user_id);
CREATE INDEX IF NOT EXISTS usage_runs_status ON usage_runs (status);

-- Changed limits (usage.LIMITS has the defaults); read on every reservation.
CREATE TABLE IF NOT EXISTS usage_limits (
    key     TEXT PRIMARY KEY,
    value   REAL NOT NULL,
    updated REAL NOT NULL
);

-- Usage state, e.g. 'snowflake_paused': the UTC day Snowflake's monitor stopped the warehouse.
CREATE TABLE IF NOT EXISTS usage_flags (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

-- Sign-in sessions: the cookie holds the token, the table its SHA-256.
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id    TEXT NOT NULL,
    expires    REAL NOT NULL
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


# Resolved per call: tests patch workspace.ROOT.
def connect() -> sqlite3.Connection:
    workspace.ROOT.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(workspace.ROOT / "conversations.sqlite")
    db.executescript(SCHEMA)
    migrate(db)
    return db


def migrate(db: sqlite3.Connection) -> None:
    """Bring a database made by an older version up to date.

    Columns added after a table's creation must be added here.
    """
    columns = [row[1] for row in db.execute("PRAGMA table_info(conversations)")]
    if "project_id" not in columns:
        db.execute("ALTER TABLE conversations ADD COLUMN project_id TEXT")
    if "industry" not in columns:
        db.execute("ALTER TABLE conversations ADD COLUMN industry TEXT")
    if "title" not in columns:
        db.execute("ALTER TABLE conversations ADD COLUMN title TEXT")
    if "disabled_sources" not in columns:
        db.execute(
            "ALTER TABLE conversations ADD COLUMN disabled_sources TEXT NOT NULL DEFAULT '[]'"
        )
    if "owner_id" not in columns:
        db.execute("ALTER TABLE conversations ADD COLUMN owner_id TEXT NOT NULL DEFAULT 'local'")
    columns = [row[1] for row in db.execute("PRAGMA table_info(projects)")]
    if "industry" not in columns:
        db.execute("ALTER TABLE projects ADD COLUMN industry TEXT")
    if "workflow" not in columns:
        db.execute("ALTER TABLE projects ADD COLUMN workflow TEXT")
    if "owner_id" not in columns:
        db.execute("ALTER TABLE projects ADD COLUMN owner_id TEXT NOT NULL DEFAULT 'local'")
    if "demo" not in columns:
        db.execute("ALTER TABLE projects ADD COLUMN demo INTEGER NOT NULL DEFAULT 0")
    columns = [row[1] for row in db.execute("PRAGMA table_info(proposals)")]
    if "kind" not in columns:
        db.execute("ALTER TABLE proposals ADD COLUMN kind TEXT NOT NULL DEFAULT 'document'")
