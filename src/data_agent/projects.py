"""Projects: a group of chats that share documents, saved artifacts and instructions.

    workspace/projects/<project id>/files/   uploaded documents + saved artifacts

Each file has a project_files row (db.py): kind (upload or artifact),
description and source chat. Projects are not cached in memory.
"""

import os
import shutil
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
    instructions: str = ""  # added to the system prompt of the project's chats
    created: float = field(default_factory=time.time)
    industry: str | None = None
    workflow: str | None = None  # the skill that made it
    owner_id: str = "local"  # users.id; "local" without sign-in
    demo: bool = False  # readable by every user (hosted demo)


def files_folder(project_id: str) -> Path:
    """The project's files/ folder (made if missing)."""
    folder = workspace.ROOT / "projects" / project_id / "files"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def create(
    name: str,
    industry: str | None = None,
    instructions: str = "",
    workflow: str | None = None,
    owner_id: str = "local",
) -> Project:
    project = Project(
        id=uuid.uuid4().hex,
        name=name,
        instructions=instructions,
        industry=industry,
        workflow=workflow,
        owner_id=owner_id,
    )
    with closing(database.connect()) as db, db:
        db.execute(
            """INSERT INTO projects (id, name, instructions, created, industry, workflow, owner_id)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (
                project.id,
                project.name,
                project.instructions,
                project.created,
                project.industry,
                project.workflow,
                project.owner_id,
            ),
        )
    files_folder(project.id)
    return project


COLUMNS = "id, name, instructions, created, industry, workflow, owner_id, demo"


def row_project(row: tuple) -> Project:
    return Project(*row[:-1], demo=bool(row[-1]))


def get(project_id: str) -> Project | None:
    with closing(database.connect()) as db:
        row = db.execute(f"SELECT {COLUMNS} FROM projects WHERE id = ?", (project_id,)).fetchone()
    return row_project(row) if row else None


def list_all() -> list[Project]:
    """Every project, newest first."""
    with closing(database.connect()) as db:
        rows = db.execute(f"SELECT {COLUMNS} FROM projects ORDER BY created DESC").fetchall()
    return [row_project(row) for row in rows]


def update(project_id: str, name: str | None = None, instructions: str | None = None) -> None:
    """Change the name and/or the instructions (None = leave as it is)."""
    with closing(database.connect()) as db, db:
        if name is not None:
            db.execute("UPDATE projects SET name = ? WHERE id = ?", (name, project_id))
        if instructions is not None:
            db.execute(
                "UPDATE projects SET instructions = ? WHERE id = ?", (instructions, project_id)
            )


def set_demo(project_id: str, demo: bool) -> None:
    with closing(database.connect()) as db, db:
        db.execute("UPDATE projects SET demo = ? WHERE id = ?", (int(demo), project_id))


def set_workflow(project_id: str, workflow: str) -> None:
    with closing(database.connect()) as db, db:
        db.execute("UPDATE projects SET workflow = ? WHERE id = ?", (workflow, project_id))


def delete(project_id: str) -> None:
    """Delete the project's row, its file rows and its folder. Its chats and
    schedules are deleted by the caller."""
    with closing(database.connect()) as db, db:
        db.execute("DELETE FROM project_files WHERE project_id = ?", (project_id,))
        db.execute("DELETE FROM projects WHERE id = ?", (project_id,))
    shutil.rmtree(workspace.ROOT / "projects" / project_id, ignore_errors=True)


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

    Rows whose file is missing on disk are skipped.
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

    `source` must already be checked (workspace.safe_file on outputs/). A taken
    name gets a suffix ("chart (2).png"); existing files are not overwritten.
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
    # Atomic replace; does not follow a symlink at the target.
    temporary = folder / f".{uuid.uuid4().hex}.part"
    temporary.write_bytes(data)
    os.replace(temporary, folder / final)
    add_file(project_id, final, "artifact", description, source_conversation)
    return final


def split_name(name: str) -> tuple[str, str]:
    """'chart.png' -> ('chart', '.png'); 'map.vl.json' -> ('map', '.vl.json')."""
    if name.lower().endswith(".vl.json"):
        return name[: -len(".vl.json")], name[-len(".vl.json") :]
    return Path(name).stem, Path(name).suffix


def delete_file(project_id: str, name: str) -> bool:
    """Remove the file and its row. False if there was no such file."""
    if not workspace.UPLOAD_NAME.match(name):  # confine to files/
        return False
    with closing(database.connect()) as db, db:
        deleted = db.execute(
            "DELETE FROM project_files WHERE project_id = ? AND name = ?", (project_id, name)
        ).rowcount
    path = files_folder(project_id) / name
    # unlink() removes the symlink itself.
    existed = path.is_file() or path.is_symlink()
    path.unlink(missing_ok=True)
    return bool(deleted) or existed


def delete_artifact_of(project_id: str, name: str, conversation_id: str) -> bool:
    """Delete an artifact the given chat saved; False for any other file."""
    with closing(database.connect()) as db:
        row = db.execute(
            """SELECT 1 FROM project_files WHERE project_id = ? AND name = ?
               AND kind = 'artifact' AND source_conversation = ?""",
            (project_id, name, conversation_id),
        ).fetchone()
    return bool(row) and delete_file(project_id, name)


def rename_file(project_id: str, name: str, new_name: str) -> str:
    """Rename a file in files/ (and its row). Returns the new name.

    The extension is kept, and an existing file is not overwritten (ValueError).
    A chart's picture (x.png beside x.vl.json) is renamed with it.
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
    # Case-only rename on a case-insensitive file system.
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
