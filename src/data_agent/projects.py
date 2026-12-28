"""Projects: a group of chats that share documents, saved artifacts and instructions.

    workspace/projects/<project id>/files/   uploaded documents + saved artifacts

Each file also has a row in the project_files table (see db.py) saying what
it is: an upload or an artifact, a description, and the chat that made it.
Unlike conversations, projects are not kept in memory: nothing about them
runs for long, so every call simply reads or writes the database.
"""

import os
import time
import uuid
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path

from data_agent import db as database
from data_agent import workspace


@dataclass
class Project:
    id: str
    name: str
    instructions: str = ""  # added to the agent's system prompt in every chat
    created: float = field(default_factory=time.time)
    industry: str | None = None  # an id from industries.yaml


def files_folder(project_id: str) -> Path:
    """The project's files/ folder (made if missing)."""
    folder = workspace.ROOT / "projects" / project_id / "files"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def create(name: str, industry: str | None = None, instructions: str = "") -> Project:
    project = Project(id=uuid.uuid4().hex, name=name, instructions=instructions, industry=industry)
    with closing(database.connect()) as db, db:
        db.execute(
            """INSERT INTO projects (id, name, instructions, created, industry)
               VALUES (?, ?, ?, ?, ?)""",
            (project.id, project.name, project.instructions, project.created, project.industry),
        )
    files_folder(project.id)
    return project


def get(project_id: str) -> Project | None:
    with closing(database.connect()) as db:
        row = db.execute(
            "SELECT id, name, instructions, created, industry FROM projects WHERE id = ?",
            (project_id,),
        ).fetchone()
    return Project(*row) if row else None


def list_all() -> list[Project]:
    """Every project, newest first."""
    with closing(database.connect()) as db:
        rows = db.execute(
            "SELECT id, name, instructions, created, industry FROM projects ORDER BY created DESC"
        ).fetchall()
    return [Project(*row) for row in rows]


def update(project_id: str, name: str | None = None, instructions: str | None = None) -> None:
    """Change the name and/or the instructions (None = leave as it is)."""
    with closing(database.connect()) as db, db:
        if name is not None:
            db.execute("UPDATE projects SET name = ? WHERE id = ?", (name, project_id))
        if instructions is not None:
            db.execute(
                "UPDATE projects SET instructions = ? WHERE id = ?", (instructions, project_id)
            )


def add_file(
    project_id: str,
    name: str,
    kind: str,
    description: str = "",
    source_conversation: str | None = None,
) -> None:
    """Record a file that is now in files/. The same name again replaces the row."""
    with closing(database.connect()) as db, db:
        db.execute(
            """INSERT OR REPLACE INTO project_files
               (project_id, name, kind, description, source_conversation, created)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (project_id, name, kind, description, source_conversation, time.time()),
        )


def list_files(project_id: str) -> list[dict]:
    """The project's files, newest first, with their size.

    Only rows whose file is really there: a file deleted by hand simply
    disappears from the list.
    """
    with closing(database.connect()) as db:
        rows = db.execute(
            """SELECT name, kind, description, source_conversation, created
               FROM project_files WHERE project_id = ? ORDER BY created DESC""",
            (project_id,),
        ).fetchall()
    folder = files_folder(project_id)
    files = []
    for name, kind, description, source_conversation, created in rows:
        path = workspace.safe_file(folder, name)
        if path is None:
            continue
        files.append(
            {
                "name": name,
                "kind": kind,
                "description": description,
                "source_conversation": source_conversation,
                "created": created,
                "size": path.stat().st_size,
            }
        )
    return files


MAX_ARTIFACT_BYTES = 25_000_000


def save_artifact(
    project_id: str,
    source: Path,
    name: str,
    description: str,
    source_conversation: str,
) -> str:
    """Copy a chat's output file into the project. Returns the name it got.

    `source` must already be checked (workspace.safe_file on outputs/). If the
    name is taken, "chart.png" becomes "chart (2).png": saving never
    overwrites anything already in the project.
    """
    if not workspace.UPLOAD_NAME.match(name) or Path(name).suffix.lower() not in (
        workspace.PROJECT_TYPES
    ):
        allowed = " ".join(sorted(workspace.PROJECT_TYPES))
        raise ValueError(f"Can't save {name!r}: use a simple file name ending in one of {allowed}")
    data = source.read_bytes()
    if len(data) > MAX_ARTIFACT_BYTES:
        raise ValueError(f"{source.name} is over {MAX_ARTIFACT_BYTES // 1_000_000} MB.")

    folder = files_folder(project_id)
    base, extension = split_name(name)
    final = name
    number = 2
    while (folder / final).exists() or (folder / final).is_symlink():
        final = f"{base} ({number}){extension}"
        number += 1
    # Temporary file, then rename: never half-written, never through a symlink.
    temporary = folder / f".{uuid.uuid4().hex}.part"
    temporary.write_bytes(data)
    os.replace(temporary, folder / final)
    add_file(project_id, final, "artifact", description, source_conversation)
    return final


def split_name(name: str) -> tuple[str, str]:
    """'chart.png' -> ('chart', '.png'). A chart spec keeps its double extension:
    'map.vl.json' -> ('map', '.vl.json'), so a renamed copy is still a chart."""
    if name.lower().endswith(".vl.json"):
        return name[: -len(".vl.json")], name[-len(".vl.json") :]
    return Path(name).stem, Path(name).suffix


def delete_file(project_id: str, name: str) -> bool:
    """Remove the file and its row. False if there was no such file."""
    if not workspace.UPLOAD_NAME.match(name):  # no "/" or "..": stay inside files/
        return False
    with closing(database.connect()) as db, db:
        deleted = db.execute(
            "DELETE FROM project_files WHERE project_id = ? AND name = ?", (project_id, name)
        ).rowcount
    path = files_folder(project_id) / name
    # unlink() removes a symlink itself, never the file it points to.
    existed = path.is_file() or path.is_symlink()
    path.unlink(missing_ok=True)
    return bool(deleted) or existed


def rename_file(project_id: str, name: str, new_name: str) -> str:
    """Rename a file in files/ (and its row). Returns the new name.

    The type stays the same (a CSV stays a CSV: the agent and the editors go
    by the extension), and an existing file is never overwritten. A chart's
    picture (x.png beside x.vl.json) follows its chart.
    """
    folder = files_folder(project_id)
    if workspace.safe_file(folder, name) is None or not workspace.UPLOAD_NAME.match(name):
        raise FileNotFoundError(name)
    if not workspace.UPLOAD_NAME.match(new_name):
        raise ValueError("Use letters, digits, spaces and . _ ( ) - in the name.")
    old_base, extension = split_name(name)
    new_base, new_extension = split_name(new_name)
    if new_extension.lower() != extension.lower():
        raise ValueError(f"Keep the {extension} ending: the type can't change.")
    if new_name == name:
        return name
    target = folder / new_name
    # Case-only renames on macOS: the "existing" file is this very file.
    if (target.exists() or target.is_symlink()) and new_name.lower() != name.lower():
        raise ValueError(f"There is already a file named {new_name}.")
    os.rename(folder / name, target)
    with closing(database.connect()) as db, db:
        db.execute(
            "UPDATE project_files SET name = ? WHERE project_id = ? AND name = ?",
            (new_name, project_id, name),
        )
        if extension.lower() == ".vl.json":
            picture, new_picture = f"{old_base}.png", f"{new_base}.png"
            if workspace.safe_file(folder, picture) and not (folder / new_picture).exists():
                os.rename(folder / picture, folder / new_picture)
                db.execute(
                    "UPDATE project_files SET name = ? WHERE project_id = ? AND name = ?",
                    (new_picture, project_id, picture),
                )
    return new_name
