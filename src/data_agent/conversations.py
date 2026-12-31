"""Conversations, persisted in SQLite (one row each; schema in db.py).

`history` and `turns` are stored as JSON text.
"""

import json
import shutil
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
    history: list[dict] = field(default_factory=list)
    # The page's transcript: [{"question": "...", "events": [...]}]. Unlike
    # `history` (what Claude sees), it keeps failed turns.
    turns: list[dict] = field(default_factory=list)
    created: float = field(default_factory=time.time)
    project_id: str | None = None
    industry: str | None = None  # industries.yaml id
    title: str | None = None  # set by a rename; None: derived from the first question
    disabled_sources: list[str] = field(default_factory=list)  # data_sources.yaml ids
    owner_id: str = "local"  # users.id; "local" without sign-in
    # Not persisted.
    lock: threading.Lock = field(default_factory=threading.Lock)
    # Not persisted: the browser's last reported IANA time zone.
    timezone: str | None = None
    # Not persisted: the running turn's usage.RunBudget (None between turns).
    budget: object = None


def new(
    project_id: str | None = None, industry: str | None = None, owner_id: str = "local"
) -> Conversation:
    conversation_id = uuid.uuid4().hex
    workspace_path = workspace.create(conversation_id)
    return Conversation(
        id=conversation_id,
        workspace=workspace_path,
        project_id=project_id,
        industry=industry,
        owner_id=owner_id,
    )


def save(conversation: Conversation) -> None:
    """Insert the conversation, or update it if it is already saved."""
    with closing(database.connect()) as db, db:
        db.execute(
            """INSERT INTO conversations
               (id, created, history, turns, project_id, industry, title, disabled_sources,
                owner_id)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT (id) DO UPDATE
               SET history = excluded.history, turns = excluded.turns,
                   disabled_sources = excluded.disabled_sources""",
            (
                conversation.id,
                conversation.created,
                json.dumps(conversation.history),
                json.dumps(conversation.turns),
                conversation.project_id,
                conversation.industry,
                conversation.title,
                json.dumps(conversation.disabled_sources),
                conversation.owner_id,
            ),
        )


def set_title(conversation_id: str, title: str | None) -> None:
    """Save a renamed title (None: derive it from the first question again)."""
    with closing(database.connect()) as db, db:
        db.execute("UPDATE conversations SET title = ? WHERE id = ?", (title, conversation_id))


def set_disabled_sources(conversation_id: str, disabled: list[str]) -> None:
    with closing(database.connect()) as db, db:
        db.execute(
            "UPDATE conversations SET disabled_sources = ? WHERE id = ?",
            (json.dumps(disabled), conversation_id),
        )


def delete(conversation_id: str) -> None:
    """Delete the conversation's row, its proposals and its workspace folder."""
    with closing(database.connect()) as db, db:
        db.execute("DELETE FROM conversations WHERE id = ?", (conversation_id,))
        db.execute("DELETE FROM proposals WHERE conversation_id = ?", (conversation_id,))
    shutil.rmtree(workspace.ROOT / conversation_id, ignore_errors=True)


def load_all() -> list[Conversation]:
    """Every saved conversation, oldest first."""
    with closing(database.connect()) as db:
        rows = db.execute(
            "SELECT id, created, history, turns, project_id, industry, title, disabled_sources,"
            " owner_id FROM conversations ORDER BY created"
        ).fetchall()
    return [
        Conversation(
            id=conversation_id,
            workspace=workspace.create(conversation_id),
            created=created,
            history=json.loads(history),
            turns=json.loads(turns),
            project_id=project_id,
            industry=industry,
            title=title,
            disabled_sources=json.loads(disabled or "[]"),
            owner_id=owner_id,
        )
        for (
            conversation_id,
            created,
            history,
            turns,
            project_id,
            industry,
            title,
            disabled,
            owner_id,
        ) in rows
    ]


def runs_of(project_id: str, workflow_id: str) -> list[dict]:
    """Every run of a workflow in the project's saved chats, newest first:
    {"conversation_id", "at", "status" ('running', 'ok', 'failed'), "answer",
    "scheduled"}. Turns are saved when they end: a run in progress is absent
    (its schedule's last_status is 'running')."""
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
