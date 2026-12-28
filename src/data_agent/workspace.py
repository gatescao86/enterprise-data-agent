"""Conversation workspaces: one folder per conversation, shared by SQL and Python.

    workspace/<conversation id>/
      data/      datasets (.parquet), saved by run_sql(save_as=...) or by Python
      outputs/   charts, reports and CSVs for the user (the artifacts)
      uploads/   files the user uploaded (PDF, CSV, Excel); read-only in the sandbox

SQL runs here on the host and writes into data/. Python runs in a Docker
container that sees ONLY this folder, mounted at /workspace.

Every function takes the folder (`work`) as an argument instead of using a
global, so two conversations (e.g. two browser tabs) never share files.
"""

import re
from datetime import date
from decimal import Decimal
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2] / "workspace"

# Lowercase letters, digits and underscores only: no "/" or "..", so a dataset
# name can never point outside data/ (a "path traversal" attack).
DATASET_NAME = re.compile(r"^[a-z][a-z0-9_]{0,63}$")

# Uploaded file names: no "/" or "\\", and no leading dot (hidden files).
# The browser replaces any other character with "_" before uploading.
UPLOAD_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._()-]{0,99}$")
UPLOAD_TYPES = {".pdf", ".csv", ".xlsx", ".xls"}
# What can be saved to a project from a chat's outputs/: documents, charts, reports.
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

    Two attacks to stop:
    - "../" in the path (outputs/../../.env), or an absolute path.
    - A symlink. The sandbox can create outputs/chart.png -> /Users/you/.env.
      Inside the container that link points nowhere, but this server runs on
      the host, where following it would read your real file.

    One rule covers both: the path must already be in its final form.
    resolve() removes ".." and follows every symlink; if that changes the
    path at all, something is being redirected, so we refuse.
    """
    if "\0" in path:  # a null byte makes the OS calls below crash
        return None
    folder = folder.resolve()
    candidate = folder / path
    if not candidate.is_relative_to(folder) or candidate.resolve() != candidate:
        return None
    if not candidate.is_file():  # missing, or a folder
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
        # Snowflake gives NUMBER(p, s>0) as Decimal and DATE as datetime.date.
        # Both arrive as slow "object" columns that break math; convert them.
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
