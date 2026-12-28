"""Conversations, and saving them in SQLite so they survive a server restart.

One row per conversation (the table is in db.py). `history` and `turns` are
lists of plain dicts, so they are stored as JSON text: simple, and nothing
ever needs to query inside them.
"""

import json
import threading
import time
import uuid
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path

from data_agent import db as database
from data_agent import workspace


@dataclass
class Conversation:
    id: str
    workspace: Path
    history: list[dict] = field(default_factory=list)  # Default history is an empty list
    # What the web page shows, replayed when you reopen a conversation:
    # [{"question": "...", "events": [...]}]. Separate from `history`, which is
    # what Claude sees (and loses failed turns, while the page keeps them).
    turns: list[dict] = field(default_factory=list)
    created: float = field(default_factory=time.time)  # for newest-first lists
    project_id: str | None = None  # the project it belongs to, set when created
    industry: str | None = None  # the industry it was started in (industries.yaml id)
    # Not saved: a restarted server has no turns running.
    lock: threading.Lock = field(default_factory=threading.Lock)
    # Not saved: the user's time zone, as the browser last said (for schedules).
    timezone: str | None = None


def new(project_id: str | None = None, industry: str | None = None) -> Conversation:
    conversation_id = uuid.uuid4().hex  # Assign a random ID to the conversation
    workspace_path = workspace.create(conversation_id)  # Create a workspace for the conversation
    return Conversation(
        id=conversation_id, workspace=workspace_path, project_id=project_id, industry=industry
    )


def save(conversation: Conversation) -> None:
    """Insert the conversation, or update it if it is already saved."""
    # closing() closes the file; `with db` commits (or rolls back on error).
    with closing(database.connect()) as db, db:
        db.execute(
            """INSERT INTO conversations (id, created, history, turns, project_id, industry)
               VALUES (?, ?, ?, ?, ?, ?)
               ON CONFLICT (id) DO UPDATE
               SET history = excluded.history, turns = excluded.turns""",
            (
                conversation.id,
                conversation.created,
                json.dumps(conversation.history),
                json.dumps(conversation.turns),
                conversation.project_id,
                conversation.industry,
            ),
        )


def load_all() -> list[Conversation]:
    """Every saved conversation, oldest first."""
    with closing(database.connect()) as db:
        rows = db.execute(
            "SELECT id, created, history, turns, project_id, industry"
            " FROM conversations ORDER BY created"
        ).fetchall()
    return [
        Conversation(
            id=conversation_id,
            workspace=workspace.create(conversation_id),  # reuses the existing folder
            created=created,
            history=json.loads(history),
            turns=json.loads(turns),
            project_id=project_id,
            industry=industry,
        )
        for conversation_id, created, history, turns, project_id, industry in rows
    ]


def runs_of(project_id: str, workflow_id: str) -> list[dict]:
    """Every run of a workflow in the project's saved chats, newest first:
    {"conversation_id", "at", "status" ('running', 'ok', 'failed'), "answer",
    "scheduled"}. A turn is saved when it ends, so a run still going is not here
    yet (its schedule's last_status says 'running')."""
    with closing(database.connect()) as db:
        rows = db.execute(
            "SELECT id, turns FROM conversations WHERE project_id = ?", (project_id,)
        ).fetchall()
    runs = []
    for conversation_id, turns in rows:
        for turn in json.loads(turns):
            workflow = turn.get("workflow") or {}
            if workflow.get("id") != workflow_id:
                continue
            events = turn.get("events", [])
            kinds = {event["type"] for event in events}
            answers = [event["text"] for event in events if event["type"] == "answer"]
            status = "failed" if "error" in kinds else "ok" if "done" in kinds else "running"
            run = {"conversation_id": conversation_id, "at": turn.get("at"), "status": status}
            run["answer"] = answers[-1] if answers else ""
            run["scheduled"] = bool(workflow.get("scheduled"))
            runs.append(run)
    return sorted(runs, key=lambda run: run["at"] or 0, reverse=True)


def workflow_runs(project_id: str) -> list[dict]:
    """The workflow runs (each turn's `workflow`: id, inputs, ...) made in the
    project's saved chats, oldest first."""
    with closing(database.connect()) as db:
        rows = db.execute(
            "SELECT turns FROM conversations WHERE project_id = ? ORDER BY created", (project_id,)
        ).fetchall()
    return [
        turn["workflow"] for (turns,) in rows for turn in json.loads(turns) if turn.get("workflow")
    ]
