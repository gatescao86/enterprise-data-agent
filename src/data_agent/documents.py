"""Side-pane documents: markdown or text files in a chat's outputs/ or a project's files.

The user saves edits directly; the agent's edit_document calls become
proposals, which leave the file untouched until the user accepts them.

Proposals are stored in the database: the sandbox can write anywhere in the workspace.
"""

import hashlib
import os
import time
import uuid
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from data_agent import db as database
from data_agent import projects, workspace
from data_agent.conversations import Conversation

TYPES = {".md", ".txt"}
MAX_CHARS = 1_000_000


class Changed(Exception):
    """The file changed after the text being saved was read (another save won)."""


def is_document(name: str) -> bool:
    return Path(name).suffix.lower() in TYPES


def locate(folder: Path, name: str) -> Path | None:
    """The document folder/<name>, or None if it is missing, not allowed or not a document."""
    if not is_document(name):
        return None
    return workspace.safe_file(folder, name)


def in_chat(conversation: Conversation, path: str) -> Path | None:
    """A chat's document by the path the agent uses: outputs/x.md, or
    project/x.md in a project chat."""
    top, _, rest = path.partition("/")
    if top == "outputs":
        return locate(conversation.workspace / "outputs", rest)
    if top == "project" and conversation.project_id:
        return locate(projects.files_folder(conversation.project_id), rest)
    return None


def version(text: str) -> str:
    """A short fingerprint of the content: equal text, equal version."""
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def read(file: Path) -> dict:
    text = file.read_text(errors="replace")
    return {"text": text, "version": version(text)}


def write(file: Path, text: str, base_version: str | None = None) -> str:
    """Save text over the document; returns its new version.

    With base_version: raises Changed unless the file is still at that version.
    """
    if len(text) > MAX_CHARS:
        raise ValueError(f"The document is over {MAX_CHARS:,} characters.")
    if base_version is not None and read(file)["version"] != base_version:
        raise Changed()
    # Atomic replace; does not follow a symlink at the target.
    temporary = file.parent / f".{uuid.uuid4().hex}.part"
    temporary.write_text(text)
    os.replace(temporary, file)
    return version(text)


# ---- Proposals: the agent's changes, waiting for the user ---------------------


@dataclass
class Proposal:
    id: str
    conversation_id: str
    path: str
    base_text: str
    proposed_text: str
    status: str  # 'pending', 'resolved' or 'discarded'
    kind: str = "document"  # or 'sheet' (sheets.py: texts are a version and JSON)


COLUMNS = "id, conversation_id, path, base_text, proposed_text, status, kind"


def apply_edits(text: str, edits: list[dict]) -> str:
    """Each edit replaces old_text, which must appear exactly once, with new_text."""
    if not edits:
        raise ValueError("Give at least one edit.")
    for number, edit in enumerate(edits, start=1):
        old, new = edit.get("old_text", ""), edit.get("new_text", "")
        if not old:
            raise ValueError(f"Edit {number}: old_text is empty.")
        count = text.count(old)
        if count != 1:
            problem = "isn't in the document" if count == 0 else f"appears {count} times"
            raise ValueError(
                f"Edit {number}: old_text {problem}. Copy it exactly from the document, "
                "with enough words around it to appear once. No edit was applied."
            )
        text = text.replace(old, new)
    return text


def propose(conversation: Conversation, path: str, edits: list[dict]) -> int:
    """Record the agent's edits to a document as a proposal; returns how many
    edits it has made to it in all.

    Further calls extend the document's pending proposal. If the file changed
    since that proposal was made, it is dropped and a new one starts from the file.
    """
    file = in_chat(conversation, path)
    if file is None:
        raise ValueError(f"No document at {path}. Edit .md or .txt files in outputs/ or project/.")
    current = file.read_text(errors="replace")
    existing = pending_for(conversation.id, path)
    if existing and existing.base_text != current:
        set_status(existing.id, "discarded")
        existing = None
    start = existing.proposed_text if existing else current
    proposed = apply_edits(start, edits)
    if len(proposed) > MAX_CHARS:
        raise ValueError(f"The document would be over {MAX_CHARS:,} characters.")
    with closing(database.connect()) as db, db:
        if existing:
            db.execute(
                "UPDATE proposals SET proposed_text = ?, edits = edits + ? WHERE id = ?",
                (proposed, len(edits), existing.id),
            )
            return db.execute(
                "SELECT edits FROM proposals WHERE id = ?", (existing.id,)
            ).fetchone()[0]
        db.execute(
            "INSERT INTO proposals (id, conversation_id, path, base_text, proposed_text, status, "
            "edits, created) VALUES (?, ?, ?, ?, ?, 'pending', ?, ?)",
            (uuid.uuid4().hex, conversation.id, path, current, proposed, len(edits), time.time()),
        )
    return len(edits)


def pending(conversation_id: str) -> list[Proposal]:
    with closing(database.connect()) as db:
        rows = db.execute(
            f"SELECT {COLUMNS} FROM proposals WHERE conversation_id = ? AND status = 'pending' "
            "ORDER BY created",
            (conversation_id,),
        ).fetchall()
    return [Proposal(*row) for row in rows]


def pending_for(conversation_id: str, path: str) -> Proposal | None:
    return next((p for p in pending(conversation_id) if p.path == path), None)


def get(proposal_id: str) -> Proposal | None:
    with closing(database.connect()) as db:
        row = db.execute(f"SELECT {COLUMNS} FROM proposals WHERE id = ?", (proposal_id,)).fetchone()
    return Proposal(*row) if row else None


def set_status(proposal_id: str, status: str) -> None:
    with closing(database.connect()) as db, db:
        db.execute("UPDATE proposals SET status = ? WHERE id = ?", (status, proposal_id))


def resolve(conversation: Conversation, proposal: Proposal, text: str | None) -> str | None:
    """Finish a review: write the accepted text (None: all rejected, file left
    as is). Returns the file's new version.

    Raises Changed if the file changed since the proposal was made.
    """
    file = in_chat(conversation, proposal.path)
    if file is None:
        raise ValueError(f"{proposal.path} no longer exists.")
    if file.read_text(errors="replace") != proposal.base_text:
        set_status(proposal.id, "discarded")
        raise Changed()
    new_version = None
    if text is not None:
        new_version = write(file, text)
    set_status(proposal.id, "resolved" if text is not None else "discarded")
    return new_version
