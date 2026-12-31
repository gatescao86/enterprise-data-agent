"""Conversation workspaces: one folder per conversation, shared by SQL and Python.

    workspace/<conversation id>/
      data/      datasets (.parquet), saved by run_sql(save_as=...) or by Python
      outputs/   charts, reports and CSVs for the user (the artifacts)
      uploads/   files the user uploaded (PDF, CSV, Excel); read-only in the sandbox

SQL runs on the host and writes into data/. Python runs in a container that
mounts only this folder, at /workspace.
"""

import os
import re
from datetime import date
from decimal import Decimal
from pathlib import Path

import pandas as pd

from data_agent import config  # noqa: F401 (loads .env before WORKSPACE_DIR is read)

# WORKSPACE_DIR: where conversations, projects and the database live (a server's
# persistent disk); the repo's workspace/ by default.
ROOT = Path(os.environ.get("WORKSPACE_DIR") or Path(__file__).resolve().parents[2] / "workspace")

# Confines dataset names to data/.
DATASET_NAME = re.compile(r"^[a-z][a-z0-9_]{0,63}$")

# Uploaded file names: no "/" or "\\", no leading dot.
UPLOAD_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._()-]{0,99}$")
UPLOAD_TYPES = {".pdf", ".csv", ".xlsx", ".xls"}
# Extensions that can be saved from outputs/ to a project.
PROJECT_TYPES = UPLOAD_TYPES | {
    ".png",
    ".jpg",
    ".jpeg",
    ".webp",
    ".svg",
    ".html",
    ".md",
    ".txt",
    ".json",
}


def create(conversation_id: str) -> Path:
    """Make (or reuse) the folder for one conversation."""
    work = ROOT / conversation_id
    (work / "data").mkdir(parents=True, exist_ok=True)
    (work / "outputs").mkdir(exist_ok=True)
    (work / "uploads").mkdir(exist_ok=True)
    return work


def valid_upload_name(name: str) -> bool:
    return bool(UPLOAD_NAME.match(name)) and Path(name).suffix.lower() in UPLOAD_TYPES


def safe_file(folder: Path, path: str) -> Path | None:
    """The file at folder/<path>, or None if it is missing or not allowed.

    Security: rejects "..", absolute paths and symlinks (the sandbox can plant
    a link to a host file). The path must equal its resolve().
    """
    if "\0" in path:  # a null byte raises in the OS calls below
        return None
    folder = folder.resolve()
    candidate = folder / path
    if not candidate.is_relative_to(folder) or candidate.resolve() != candidate:
        return None
    if not candidate.is_file():
        return None
    return candidate


def dataset_path(work: Path, name: str) -> Path:
    if not DATASET_NAME.match(name):
        raise ValueError(
            f"Invalid dataset name {name!r}: use lowercase letters, digits and underscores."
        )
    return work / "data" / f"{name}.parquet"


def save_dataset(work: Path, name: str, result: dict) -> str:
    """Save a query result as Parquet and return a short summary for Claude."""
    df = pd.DataFrame(result["rows"], columns=result["columns"])
    for col in df.columns:
        first = df[col].dropna().iloc[0] if df[col].notna().any() else None
        # Snowflake returns NUMBER(p, s>0) as Decimal and DATE as datetime.date
        # (object columns); convert them.
        if isinstance(first, Decimal):
            df[col] = df[col].astype(float)
        elif isinstance(first, date):
            df[col] = pd.to_datetime(df[col])
    df.to_parquet(dataset_path(work, name), index=False)

    types = ", ".join(f"{col} ({dtype})" for col, dtype in df.dtypes.astype(str).items())
    return (
        f"Saved {len(df)} rows to data/{name}.parquet\n"
        f"Columns: {types}\n"
        f"First rows:\n{df.head(5).to_string(index=False)}"
    )


def snapshot_outputs(work: Path) -> dict[str, int]:
    """Every file in outputs/ (relative path) with its last-modified time."""
    return {
        str(p.relative_to(work)): p.stat().st_mtime_ns
        for p in (work / "outputs").rglob("*")
        if p.is_file()
    }


def changed_outputs(work: Path, before: dict[str, int]) -> list[str]:
    """Files in outputs/ that are new or modified since `before`."""
    after = snapshot_outputs(work)
    return sorted(path for path, mtime in after.items() if before.get(path) != mtime)
