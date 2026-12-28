"""Spreadsheets the user opens in the side pane: CSV and Excel (.xlsx) files.

Edits travel as a list of operations, never as a whole new file:

  {"op": "set", "sheet": "Q1", "cell": "B3", "value": "150"}
  {"op": "insert_rows", "sheet": "Q1", "row": 5, "count": 2}   # before row 5
  {"op": "delete_rows", "sheet": "Q1", "row": 5, "count": 1}
  {"op": "insert_cols", "sheet": "Q1", "col": "C", "count": 1}  # before column C
  {"op": "delete_cols", "sheet": "Q1", "col": "C", "count": 1}

Rows and cells are numbered like a spreadsheet (row 1, column A). "sheet" is
optional: the first sheet (a CSV file has one, named after the file).

Applying operations to the file changes only what they touch: in an Excel
file, formulas, formatting and the other sheets stay as they were. The page
saves the user's edits this way, and the agent's edit_sheet tool proposes
operations that the user reviews (see documents.py for the proposals table).
"""

import csv
import hashlib
import io
import json
import os
import re
import time
import uuid
import zipfile
from contextlib import closing
from dataclasses import dataclass
from datetime import date, datetime
from datetime import time as clock_time
from pathlib import Path

from data_agent import db as database
from data_agent import documents, projects, workspace
from data_agent.conversations import Conversation

TYPES = {".csv", ".xlsx"}
MAX_ROWS = 20_000
MAX_COLS = 500
MAX_CELLS = 400_000  # what the page receives: about 10 MB of JSON at most
MAX_OPS = 2_000  # in one save or one proposal


def is_sheet(name: str) -> bool:
    return Path(name).suffix.lower() in TYPES


def locate(folder: Path, name: str) -> Path | None:
    """The spreadsheet folder/<name>, or None if missing, not allowed or not a spreadsheet."""
    if not is_sheet(name):
        return None
    return workspace.safe_file(folder, name)


def in_chat(conversation: Conversation, path: str) -> Path | None:
    """A chat's spreadsheet by the path the agent uses: uploads/x.csv,
    outputs/x.xlsx, or project/x.csv in a project chat.

    Uploads are the user's own files: the sandbox can't write to them, but
    the user (and changes they accept) can."""
    top, _, rest = path.partition("/")
    if top in ("uploads", "outputs"):
        return locate(conversation.workspace / top, rest)
    if top == "project" and conversation.project_id:
        return locate(projects.files_folder(conversation.project_id), rest)
    return None


def version(file: Path) -> str:
    return hashlib.sha256(file.read_bytes()).hexdigest()[:16]


class Changed(documents.Changed):
    """The file changed after the page (or a proposal) read it."""


# ---- Cell addresses ---------------------------------------------------------------

CELL = re.compile(r"^([A-Za-z]{1,3})([0-9]{1,7})$")


def column_number(letters: str) -> int:
    """'A' -> 1, 'Z' -> 26, 'AA' -> 27."""
    if not re.fullmatch(r"[A-Za-z]{1,3}", letters):
        raise ValueError(f"{letters!r} is not a column (use letters, e.g. C).")
    number = 0
    for letter in letters.upper():
        number = number * 26 + ord(letter) - ord("A") + 1
    return number


def column_letters(number: int) -> str:
    letters = ""
    while number:
        number, rest = divmod(number - 1, 26)
        letters = chr(ord("A") + rest) + letters
    return letters


def parse_cell(cell: str) -> tuple[int, int]:
    """'B3' -> (row 3, column 2), both counted from 1."""
    match = CELL.match(str(cell).strip())
    if not match:
        raise ValueError(f"{cell!r} is not a cell (use e.g. B3).")
    return int(match[2]), column_number(match[1])


# ---- Reading -------------------------------------------------------------------------


def text(value) -> str:
    """How a cell's value is shown and edited."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if isinstance(value, datetime):
        return value.isoformat(sep=" ", timespec="minutes" if value.second == 0 else "seconds")
    if isinstance(value, (date, clock_time)):
        return value.isoformat()
    return str(value)


def read_csv(file: Path) -> tuple[list[list[str]], dict]:
    """The rows, and how the file is written (so saving keeps its style)."""
    raw = file.read_bytes()
    encoding = "utf-8-sig" if raw.startswith(b"\xef\xbb\xbf") else "utf-8"
    content = raw.decode(encoding, errors="replace")
    try:
        delimiter = csv.Sniffer().sniff(content[:20_000], delimiters=",;\t|").delimiter
    except csv.Error:
        delimiter = ","
    newline = "\r\n" if "\r\n" in content[:20_000] else "\n"
    rows = list(csv.reader(io.StringIO(content, newline=""), delimiter=delimiter))
    return rows, {"encoding": encoding, "delimiter": delimiter, "newline": newline}


def write_csv(file: Path, rows: list[list[str]], style: dict) -> None:
    out = io.StringIO()
    writer = csv.writer(out, delimiter=style["delimiter"], lineterminator=style["newline"])
    writer.writerows(rows)
    replace(file, out.getvalue().encode(style["encoding"]))


def replace(file: Path, data: bytes) -> None:
    """Temporary file, then rename: never half-written, never through a symlink."""
    temporary = file.parent / f".{uuid.uuid4().hex}.part"
    temporary.write_bytes(data)
    os.replace(temporary, file)


def unsafe_to_edit(file: Path) -> str | None:
    """Why an Excel file must not be edited here, if it mustn't: openpyxl
    drops charts, pictures and macros when it saves a workbook."""
    try:
        with zipfile.ZipFile(file) as archive:
            names = archive.namelist()
    except zipfile.BadZipFile:
        return "This isn't a valid .xlsx file."
    if any(n.startswith(("xl/charts/", "xl/drawings/", "xl/media/")) for n in names):
        return "It has charts or pictures, which editing here would remove."
    if any(n.startswith("xl/vbaProject") for n in names):
        return "It has macros, which editing here would remove."
    return None


def load_workbook(file: Path, data_only: bool = False):
    import openpyxl  # only needed for Excel files

    return openpyxl.load_workbook(file, data_only=data_only)


def read(file: Path) -> dict:
    """Everything the page shows: each sheet's cells as text, the formulas
    (an Excel cell shows its last computed value and edits as its formula),
    the version, and whether the file can be edited here."""
    file_version = version(file)
    if file.suffix.lower() == ".csv":
        rows, _ = read_csv(file)
        sheets = [{"name": file.stem, "rows": rows, "formulas": []}]
        reason = None
    else:
        formulas_book = load_workbook(file)
        values_book = load_workbook(file, data_only=True)
        sheets = []
        for sheet in formulas_book.worksheets:
            computed = values_book[sheet.title]
            rows, formulas = [], []
            for r, row in enumerate(sheet.iter_rows(), start=1):
                if r > MAX_ROWS + 1:
                    break
                cells = []
                for c, cell in enumerate(row, start=1):
                    value = cell.value
                    if isinstance(value, str) and value.startswith("="):
                        formulas.append([r, c, value])
                        shown = computed.cell(row=r, column=c).value
                        cells.append(text(shown) if shown is not None else value)
                    else:
                        cells.append(text(value))
                rows.append(cells)
            while rows and not any(rows[-1]):  # openpyxl counts styled empty rows
                rows.pop()
            sheets.append({"name": sheet.title, "rows": rows, "formulas": formulas})
        reason = unsafe_to_edit(file)

    size = sum(len(row) for s in sheets for row in s["rows"])
    longest = max((len(s["rows"]) for s in sheets), default=0)
    widest = max((len(row) for s in sheets for row in s["rows"]), default=0)
    if longest > MAX_ROWS or widest > MAX_COLS or size > MAX_CELLS:
        reason = (
            f"It is too big to edit here (the limit is {MAX_ROWS:,} rows, {MAX_COLS} columns "
            f"and {MAX_CELLS:,} cells). Showing the first 1,000 rows."
        )
        for s in sheets:
            s["rows"] = [row[:MAX_COLS] for row in s["rows"][:1000]]
            s["formulas"] = [f for f in s["formulas"] if f[0] <= 1000 and f[1] <= MAX_COLS]
    return {"sheets": sheets, "version": file_version, "editable": reason is None, "reason": reason}


# ---- Applying operations ---------------------------------------------------------------


def typed(value: str):
    """What a typed text becomes in an Excel cell: empty, a formula, a number, or text."""
    value = str(value)
    if value == "":
        return None
    if value.startswith("="):
        return value
    # Leading zeros mean an identifier (a ZIP code, an account number): keep it text.
    if re.fullmatch(r"[+-]?(0|[1-9]\d{0,14})", value):
        return int(value)
    if re.fullmatch(r"[+-]?((0|[1-9]\d*)\.\d*|\.\d+|(0|[1-9]\d*))([eE][+-]?\d+)?", value):
        return float(value)
    if value.upper() in ("TRUE", "FALSE"):
        return value.upper() == "TRUE"
    return value


def check(op: dict) -> dict:
    """The operation with its numbers worked out, or ValueError saying what's wrong."""
    kind = op.get("op")
    if kind == "set":
        row, col = parse_cell(op.get("cell", ""))
        if row > MAX_ROWS + 1 or col > MAX_COLS:
            raise ValueError(f"{op['cell']} is beyond the editable area.")
        value = op.get("value", "")
        if not isinstance(value, (str, int, float)) or isinstance(value, bool):
            raise ValueError("A cell's value must be text or a number.")
        return {"op": "set", "row": row, "col": col, "value": str(value)}
    count = op.get("count", 1)
    if not isinstance(count, int) or not 1 <= count <= 1000:
        raise ValueError("count must be a whole number from 1 to 1000.")
    if kind in ("insert_rows", "delete_rows"):
        row = op.get("row")
        if not isinstance(row, int) or not 1 <= row <= MAX_ROWS + 1:
            raise ValueError("row must be a row number, counted from 1.")
        return {"op": kind, "row": row, "count": count}
    if kind in ("insert_cols", "delete_cols"):
        col = column_number(str(op.get("col", "")))
        if col > MAX_COLS:
            raise ValueError(f"Column {op['col']} is beyond the editable area.")
        return {"op": kind, "col": col, "count": count}
    raise ValueError(
        f"Unknown operation {kind!r}: use set, insert_rows, delete_rows, insert_cols "
        "or delete_cols."
    )


class CsvGrid:
    """A CSV file's rows, with the operations' meaning (rows grow as cells are set)."""

    def __init__(self, rows: list[list[str]]):
        self.rows = rows

    def get(self, row: int, col: int) -> str:
        if row <= len(self.rows) and col <= len(self.rows[row - 1]):
            return self.rows[row - 1][col - 1]
        return ""

    def set(self, row: int, col: int, value: str) -> None:
        while len(self.rows) < row:
            self.rows.append([])
        cells = self.rows[row - 1]
        while len(cells) < col:
            cells.append("")
        cells[col - 1] = value

    def insert_rows(self, row: int, count: int) -> None:
        self.rows[row - 1 : row - 1] = [[] for _ in range(count)]

    def delete_rows(self, row: int, count: int) -> None:
        del self.rows[row - 1 : row - 1 + count]

    def insert_cols(self, col: int, count: int) -> None:
        for cells in self.rows:
            if len(cells) >= col:
                cells[col - 1 : col - 1] = [""] * count

    def delete_cols(self, col: int, count: int) -> None:
        for cells in self.rows:
            del cells[col - 1 : col - 1 + count]


class ExcelGrid:
    """One worksheet. openpyxl moves cells on insert and delete but leaves
    formulas and merged cells pointing where they did, so after each insert
    or delete, references are moved the way Excel moves them (see moved_ref)."""

    def __init__(self, sheet, book):
        self.sheet = sheet
        self.book = book

    def get(self, row: int, col: int) -> str:
        return text(self.sheet.cell(row=row, column=col).value)

    def set(self, row: int, col: int, value: str) -> None:
        self.sheet.cell(row=row, column=col).value = typed(value)

    def insert_rows(self, row: int, count: int) -> None:
        self.sheet.insert_rows(row, count)
        self.follow("row", row, count, insert=True)

    def delete_rows(self, row: int, count: int) -> None:
        self.sheet.delete_rows(row, count)
        self.follow("row", row, count, insert=False)

    def insert_cols(self, col: int, count: int) -> None:
        self.sheet.insert_cols(col, count)
        self.follow("col", col, count, insert=True)

    def delete_cols(self, col: int, count: int) -> None:
        self.sheet.delete_cols(col, count)
        self.follow("col", col, count, insert=False)

    def follow(self, axis: str, at: int, count: int, insert: bool) -> None:
        """Point every formula in the workbook, and this sheet's merged cells,
        at where their cells went."""
        move = Move(self.sheet.title, axis, at, count, insert)
        for sheet in self.book.worksheets:
            for cell in list(sheet._cells.values()):
                if isinstance(cell.value, str) and cell.value.startswith("="):
                    cell.value = moved_formula(cell.value, sheet.title, move)
        for merged in list(self.sheet.merged_cells.ranges):
            new = moved_ref(merged.coord, move)
            self.sheet.unmerge_cells(merged.coord)
            if new != "#REF!" and ":" in new:
                self.sheet.merge_cells(new)


# ---- Moving references when rows or columns are inserted or deleted -------------------


@dataclass
class Move:
    sheet: str  # the sheet whose rows or columns moved
    axis: str  # 'row' or 'col'
    at: int  # the first row or column inserted before / deleted, from 1
    count: int
    insert: bool


END = re.compile(r"^(\$?)([A-Za-z]{1,3})?(\$?)([0-9]+)?$")  # one end of a range: $B$7, B7, B, 7


def moved_span(low: int, high: int, move: Move) -> tuple[int, int] | None:
    """Where rows (or columns) low..high are after the move; None if all deleted."""
    if move.insert:
        return (
            low + move.count if low >= move.at else low,
            high + move.count if high >= move.at else high,
        )
    last = move.at + move.count - 1
    if low >= move.at and high <= last:
        return None
    new_low = low if low < move.at else (move.at if low <= last else low - move.count)
    new_high = high if high < move.at else (move.at - 1 if high <= last else high - move.count)
    return new_low, new_high


def moved_ref(ref: str, move: Move) -> str:
    """A reference like B7, $A$2:$B$9 or C:C after the move ('#REF!' if its
    cells were deleted). Anything else (a defined name) is left as it is."""
    ends = [END.match(part) for part in ref.split(":")]
    if not 1 <= len(ends) <= 2 or not all(e and (e[2] or e[4]) for e in ends):
        return ref
    index = 2 if move.axis == "col" else 4
    values = [e[index] for e in ends]
    if any(v is None for v in values):
        return ref  # a whole column (for a row move) or whole row: unaffected
    numbers = [column_number(v) if move.axis == "col" else int(v) for v in values]
    span = moved_span(numbers[0], numbers[-1], move)
    if span is None:
        return "#REF!"
    new = [span[0], span[1]] if len(ends) == 2 else [span[0]]
    parts = []
    for end, number in zip(ends, new, strict=True):
        groups = list(end.groups(default=""))
        groups[index - 1] = column_letters(number) if move.axis == "col" else str(number)
        parts.append("".join(groups))
    return ":".join(parts)


def moved_formula(formula: str, home: str, move: Move) -> str:
    """The formula (in sheet `home`) with its references to the moved sheet moved."""
    from openpyxl.formula.tokenizer import Tokenizer

    try:
        tokens = Tokenizer(formula)
    except Exception:
        return formula  # something openpyxl can't parse: leave it alone
    changed = False
    for token in tokens.items:
        if token.type != "OPERAND" or token.subtype != "RANGE":
            continue
        prefix, _, ref = token.value.rpartition("!")
        sheet = prefix.strip("'").replace("''", "'") if prefix else home
        if sheet != move.sheet:
            continue
        new = moved_ref(ref, move)
        if new != ref:
            token.value = f"{prefix}!{new}" if prefix and new != "#REF!" else new
            changed = True
    return tokens.render() if changed else formula


def describe(op: dict, sheet: str, before: str, many_sheets: bool) -> str:
    where = f"{sheet}!" if many_sheets else ""
    kind = op["op"]
    if kind == "set":
        cell = f"{where}{column_letters(op['col'])}{op['row']}"
        return f"{cell}: {before or '(empty)'} → {op['value'] or '(empty)'}"
    noun = "row" if kind.endswith("rows") else "column"
    count = op["count"]
    plural = f"{count} {noun}s" if count > 1 else f"a {noun}"
    if noun == "row":
        last = op["row"] + count - 1
        span = f"row {op['row']}" if count == 1 else f"rows {op['row']}–{last}"
        at = op["row"]
    else:
        first = column_letters(op["col"])
        span = (
            f"column {first}"
            if count == 1
            else f"columns {first}–{column_letters(op['col'] + count - 1)}"
        )
        at = first
    sheet_name = f"{sheet}: " if many_sheets else ""
    if kind.startswith("insert"):
        return f"{sheet_name}Insert {plural} before {noun} {at}"
    return f"{sheet_name}Delete {span}"


def apply(file: Path, ops: list[dict], dry_run: bool = False) -> dict:
    """Apply the operations in order, and save unless dry_run.

    Returns what happened, for the review: each operation in words, the
    cells set and the rows inserted (where they ended up after the later
    operations), and the new version of the file.
    """
    if len(ops) > MAX_OPS:
        raise ValueError(f"At most {MAX_OPS} changes at a time.")
    excel = file.suffix.lower() == ".xlsx"
    if excel:
        reason = unsafe_to_edit(file)
        if reason:
            raise ValueError(f"{file.name} can't be edited here. {reason}")
        book = load_workbook(file)
        names = book.sheetnames
        grids = {name: ExcelGrid(book[name], book) for name in names}
    else:
        rows, style = read_csv(file)
        names = [file.stem]
        grids = {file.stem: CsvGrid(rows)}

    described, cells, inserted = [], [], []  # cells: [sheet, row, col]; inserted: [sheet, row]
    for number, raw in enumerate(ops, start=1):
        try:
            op = check(raw)
            sheet = raw.get("sheet") or names[0]
            if sheet not in grids:
                raise ValueError(f"There is no sheet named {sheet!r} (sheets: {', '.join(names)}).")
        except ValueError as e:
            raise ValueError(f"Change {number}: {e} No change was applied.") from None
        grid = grids[sheet]
        kind = op["op"]
        before = grid.get(op["row"], op["col"]) if kind == "set" else ""
        described.append(describe(op, sheet, before, len(names) > 1))
        if kind == "set":
            grid.set(op["row"], op["col"], op["value"])
            cells.append([sheet, op["row"], op["col"]])
            continue
        getattr(grid, kind)(op.get("row") or op.get("col"), op["count"])
        cells, inserted = shift(cells, inserted, sheet, op)
        if kind == "insert_rows":
            inserted += [[sheet, op["row"] + i] for i in range(op["count"])]

    if dry_run:
        return {"changes": described, "cells": cells, "inserted": inserted}
    if excel:
        out = io.BytesIO()
        book.save(out)
        replace(file, out.getvalue())
    else:
        write_csv(file, grids[file.stem].rows, style)
    return {"changes": described, "cells": cells, "inserted": inserted, "version": version(file)}


def shift(cells: list, inserted: list, sheet: str, op: dict) -> tuple[list, list]:
    """Move the remembered cells and rows the way the operation moved the sheet."""
    kind, count = op["op"], op["count"]

    def moved(position: int, at: int) -> int | None:
        if kind.startswith("insert"):
            return position + count if position >= at else position
        if at <= position < at + count:
            return None  # deleted
        return position - count if position >= at + count else position

    new_cells, new_rows = [], []
    for s, r, c in cells:
        if s != sheet:
            new_cells.append([s, r, c])
        elif kind.endswith("rows"):
            r2 = moved(r, op["row"])
            if r2 is not None:
                new_cells.append([s, r2, c])
        else:
            c2 = moved(c, op["col"])
            if c2 is not None:
                new_cells.append([s, r, c2])
    for s, r in inserted:
        if s != sheet or not kind.endswith("rows"):
            new_rows.append([s, r])
        elif (r2 := moved(r, op["row"])) is not None:
            new_rows.append([s, r2])
    return new_cells, new_rows


def save(file: Path, ops: list[dict], base_version: str) -> str:
    """The page's autosave: apply the user's edits if the file is still the
    version they were made on. Returns the new version."""
    if version(file) != base_version:
        raise Changed()
    return apply(file, ops)["version"]


# ---- The agent's proposals --------------------------------------------------------------
# Stored in the proposals table with kind 'sheet': base_text holds the version
# the operations were made against, proposed_text the operations as JSON.


def propose(conversation: Conversation, path: str, ops: list[dict]) -> list[str]:
    """Record the agent's operations as a proposal (added to a pending one for
    the same file); returns all its changes in words. Checked by applying them
    to the file without saving, so a bad operation is refused now, not at review."""
    file = in_chat(conversation, path)
    if file is None:
        raise ValueError(
            f"No spreadsheet at {path}. Edit .csv or .xlsx files in uploads/, outputs/ or project/."
        )
    if not ops:
        raise ValueError("Give at least one change.")
    current = version(file)
    existing = documents.pending_for(conversation.id, path)
    if existing and existing.base_text != current:
        documents.set_status(existing.id, "discarded")
        existing = None
    all_ops = (json.loads(existing.proposed_text) if existing else []) + ops
    result = apply(file, all_ops, dry_run=True)
    with closing(database.connect()) as db, db:
        if existing:
            db.execute(
                "UPDATE proposals SET proposed_text = ?, edits = ? WHERE id = ?",
                (json.dumps(all_ops), len(all_ops), existing.id),
            )
        else:
            db.execute(
                "INSERT INTO proposals (id, conversation_id, path, base_text, proposed_text, "
                "status, edits, created, kind) VALUES (?, ?, ?, ?, ?, 'pending', ?, ?, 'sheet')",
                (
                    uuid.uuid4().hex,
                    conversation.id,
                    path,
                    current,
                    json.dumps(all_ops),
                    len(all_ops),
                    time.time(),
                ),
            )
    return result["changes"]


def review(conversation: Conversation, proposal: documents.Proposal) -> dict:
    """What the page needs to review a proposal: each change in words, and
    the file as it would be with all of them, with the changed cells marked."""
    file = in_chat(conversation, proposal.path)
    if file is None:
        raise ValueError(f"{proposal.path} no longer exists.")
    ops = json.loads(proposal.proposed_text)
    marks = apply(file, ops, dry_run=True)
    # The preview: the same operations on a copy, read back like the file.
    preview_file = file.parent / f".{uuid.uuid4().hex}{file.suffix}"
    try:
        preview_file.write_bytes(file.read_bytes())
        apply(preview_file, ops)
        preview = read(preview_file)
    finally:
        preview_file.unlink(missing_ok=True)
    return {
        "changes": marks["changes"],
        "cells": marks["cells"],
        "inserted": marks["inserted"],
        "preview": preview["sheets"],
        "outdated": version(file) != proposal.base_text,
    }


def resolve(
    conversation: Conversation, proposal: documents.Proposal, accepted: list[int]
) -> str | None:
    """Apply the accepted changes (by their position, from 0) to the file.
    None accepted: the file is left alone. Returns the new version."""
    file = in_chat(conversation, proposal.path)
    if file is None:
        raise ValueError(f"{proposal.path} no longer exists.")
    if version(file) != proposal.base_text:
        documents.set_status(proposal.id, "discarded")
        raise Changed()
    ops = json.loads(proposal.proposed_text)
    chosen = [ops[i] for i in sorted(set(accepted)) if 0 <= i < len(ops)]
    new_version = apply(file, chosen)["version"] if chosen else None
    documents.set_status(proposal.id, "resolved" if chosen else "discarded")
    return new_version
