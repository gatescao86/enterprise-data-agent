"""Tests for spreadsheets in the side pane: CSV and Excel, edits and proposals."""

import json

import openpyxl
import pytest
from fastapi.testclient import TestClient
from openpyxl.styles import Font

from data_agent import documents, server, sheets, tools, workspace

CSV = "name,deposits\r\nAcme,100\r\nBeta,200\r\n"


@pytest.fixture
def csv_path(conversation):
    (conversation.workspace / "uploads" / "banks.csv").write_bytes(CSV.encode())
    return "uploads/banks.csv"


@pytest.fixture
def book_path(conversation):
    """A workbook with a formula, a bold header and a second sheet."""
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "Q1"
    sheet.append(["bank", "deposits"])
    sheet.append(["Acme", 100])
    sheet.append(["Beta", 200])
    sheet["B4"] = "=SUM(B2:B3)"
    sheet["A1"].font = Font(bold=True)
    book.create_sheet("Notes")["A1"] = "keep me"
    book.save(conversation.workspace / "outputs" / "banks.xlsx")
    return "outputs/banks.xlsx"


def file_of(conversation, path):
    return sheets.in_chat(conversation, path)


# ---- Reading --------------------------------------------------------------------------


def test_read_csv(conversation, csv_path):
    data = sheets.read(file_of(conversation, csv_path))
    assert data["sheets"] == [
        {
            "name": "banks",
            "rows": [["name", "deposits"], ["Acme", "100"], ["Beta", "200"]],
            "formulas": [],
        }
    ]
    assert data["editable"] and data["version"]


def test_read_excel_shows_formulas_and_every_sheet(conversation, book_path):
    data = sheets.read(file_of(conversation, book_path))
    q1, notes = data["sheets"]
    assert q1["name"] == "Q1" and notes["rows"] == [["keep me"]]
    # Never computed by Excel, so no cached value: the formula is shown.
    assert q1["rows"][3] == ["", "=SUM(B2:B3)"]
    assert q1["formulas"] == [[4, 2, "=SUM(B2:B3)"]]


@pytest.mark.parametrize(
    "path",
    ["uploads/../banks.csv", "outputs/report.md", "data/x.csv", "project/x.csv", "uploads/old.xls"],
)
def test_only_spreadsheets_in_the_chat_folders(conversation, csv_path, path):
    (conversation.workspace / "uploads" / "old.xls").write_bytes(b"x")
    assert sheets.in_chat(conversation, path) is None


def test_excel_with_a_chart_is_read_only(conversation):
    from openpyxl.chart import BarChart, Reference

    book = openpyxl.Workbook()
    sheet = book.active
    sheet.append(["a", 1])
    chart = BarChart()
    chart.add_data(Reference(sheet, min_col=2, min_row=1, max_row=1))
    sheet.add_chart(chart, "D2")
    book.save(conversation.workspace / "outputs" / "chart.xlsx")
    file = file_of(conversation, "outputs/chart.xlsx")
    data = sheets.read(file)
    assert not data["editable"] and "charts" in data["reason"]
    with pytest.raises(ValueError, match="can't be edited here"):
        sheets.apply(file, [{"op": "set", "cell": "A1", "value": "b"}])


# ---- Editing ---------------------------------------------------------------------------


def test_csv_edits_keep_the_file_style(conversation, csv_path):
    file = file_of(conversation, csv_path)
    ops = [
        {"op": "set", "cell": "B2", "value": "150"},
        {"op": "insert_rows", "row": 3, "count": 1},
        {"op": "set", "cell": "A3", "value": "New, Inc."},
        {"op": "set", "cell": "B3", "value": "50"},
    ]
    sheets.save(file, ops, sheets.version(file))
    assert (
        file.read_bytes().decode() == 'name,deposits\r\nAcme,150\r\n"New, Inc.",50\r\nBeta,200\r\n'
    )


def test_csv_semicolons_and_bom_are_kept(conversation):
    file = conversation.workspace / "outputs" / "eu.csv"
    file.write_bytes("﻿a;b\n1;2\n".encode())
    sheets.apply(file, [{"op": "set", "cell": "B2", "value": "3"}])
    assert file.read_bytes() == "﻿a;b\n1;3\n".encode()


def test_columns_insert_and_delete(conversation, csv_path):
    file = file_of(conversation, csv_path)
    sheets.apply(
        file,
        [
            {"op": "insert_cols", "col": "B", "count": 1},
            {"op": "set", "cell": "B1", "value": "state"},
        ],
    )
    assert sheets.read(file)["sheets"][0]["rows"][0] == ["name", "state", "deposits"]
    sheets.apply(file, [{"op": "delete_cols", "col": "A"}])
    assert sheets.read(file)["sheets"][0]["rows"][1] == ["", "100"]


def test_excel_edits_keep_formulas_formatting_and_sheets(conversation, book_path):
    file = file_of(conversation, book_path)
    sheets.apply(
        file,
        [
            {"op": "set", "cell": "B2", "value": "150"},
            {"op": "set", "cell": "C1", "value": "=B4*2"},
            {"op": "set", "sheet": "Q1", "cell": "A5", "value": "TRUE"},
            {"op": "set", "cell": "A3", "value": ""},
        ],
    )
    book = openpyxl.load_workbook(file)
    q1 = book["Q1"]
    assert q1["B2"].value == 150 and isinstance(q1["B2"].value, int)
    assert q1["B4"].value == "=SUM(B2:B3)"
    assert q1["C1"].value == "=B4*2"
    assert q1["A5"].value is True
    assert q1["A3"].value is None
    assert q1["A1"].font.bold
    assert book["Notes"]["A1"].value == "keep me"


def test_typed_values():
    assert sheets.typed("12") == 12
    assert sheets.typed("-3.5") == -3.5
    assert sheets.typed("1e3") == 1000.0
    assert sheets.typed("007") == "007"  # a ZIP code, not a number
    assert sheets.typed("0.25") == 0.25
    assert sheets.typed("12 banks") == "12 banks"
    assert sheets.typed("") is None


def test_a_stale_save_is_refused(conversation, csv_path):
    file = file_of(conversation, csv_path)
    old = sheets.version(file)
    sheets.save(file, [{"op": "set", "cell": "A2", "value": "X"}], old)
    with pytest.raises(sheets.Changed):
        sheets.save(file, [{"op": "set", "cell": "A2", "value": "Y"}], old)


@pytest.mark.parametrize(
    "op, message",
    [
        ({"op": "set", "cell": "ZZZZ1", "value": "x"}, "is not a cell"),
        ({"op": "set", "cell": "B2", "value": ["x"]}, "text or a number"),
        ({"op": "delete_rows", "row": 0}, "row number"),
        ({"op": "insert_cols", "col": "3"}, "is not a column"),
        ({"op": "insert_rows", "row": 2, "count": 5000}, "count"),
        ({"op": "set", "sheet": "Nope", "cell": "A1", "value": "x"}, "no sheet named"),
        ({"op": "merge"}, "Unknown operation"),
    ],
)
def test_bad_operations_change_nothing(conversation, csv_path, op, message):
    file = file_of(conversation, csv_path)
    good = {"op": "set", "cell": "A2", "value": "changed"}
    with pytest.raises(ValueError, match=message):
        sheets.apply(file, [good, op])
    assert file.read_bytes() == CSV.encode()


# ---- Proposals ---------------------------------------------------------------------------


def test_a_proposal_leaves_the_file_alone_and_describes_itself(conversation, csv_path):
    described = sheets.propose(
        conversation,
        csv_path,
        [{"op": "set", "cell": "B2", "value": "150"}, {"op": "insert_rows", "row": 2, "count": 1}],
    )
    assert described == ["B2: 100 → 150", "Insert a row before row 2"]
    assert file_of(conversation, csv_path).read_bytes() == CSV.encode()
    [proposal] = documents.pending(conversation.id)
    assert proposal.kind == "sheet"
    review = sheets.review(conversation, proposal)
    # B2 moved down to B3 when a row was inserted above it.
    assert review["cells"] == [["banks", 3, 2]]
    assert review["inserted"] == [["banks", 2]]
    assert review["preview"][0]["rows"][2] == ["Acme", "150"]
    assert not review["outdated"]


def test_later_changes_add_to_the_proposal(conversation, csv_path):
    sheets.propose(conversation, csv_path, [{"op": "set", "cell": "B2", "value": "150"}])
    described = sheets.propose(
        conversation, csv_path, [{"op": "set", "cell": "B3", "value": "250"}]
    )
    assert described == ["B2: 100 → 150", "B3: 200 → 250"]
    assert len(documents.pending(conversation.id)) == 1


def test_resolve_applies_only_the_accepted_changes(conversation, csv_path):
    sheets.propose(
        conversation,
        csv_path,
        [{"op": "set", "cell": "B2", "value": "150"}, {"op": "set", "cell": "B3", "value": "250"}],
    )
    [proposal] = documents.pending(conversation.id)
    sheets.resolve(conversation, proposal, [1])
    assert file_of(conversation, csv_path).read_bytes() == CSV.replace("200", "250").encode()
    assert documents.get(proposal.id).status == "resolved"


def test_resolve_after_the_file_changed_is_refused(conversation, csv_path):
    sheets.propose(conversation, csv_path, [{"op": "set", "cell": "B2", "value": "150"}])
    [proposal] = documents.pending(conversation.id)
    file = file_of(conversation, csv_path)
    sheets.apply(file, [{"op": "set", "cell": "A2", "value": "Changed"}])
    with pytest.raises(documents.Changed):
        sheets.resolve(conversation, proposal, [0])
    assert "150" not in file.read_text()


def test_edit_sheet_tool(conversation, csv_path):
    output = tools.run(
        "edit_sheet",
        {"step": 1, "path": csv_path, "changes": [{"op": "set", "cell": "B2", "value": "150"}]},
        conversation,
    )
    assert "Proposed 1 change(s) to uploads/banks.csv" in output and "B2: 100 → 150" in output


def test_edit_sheet_refuses_other_files(conversation):
    with pytest.raises(ValueError, match="No spreadsheet at outputs/x.md"):
        tools.run("edit_sheet", {"path": "outputs/x.md", "changes": [{"op": "set"}]}, conversation)


# ---- The web API -------------------------------------------------------------------------


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(workspace, "ROOT", tmp_path)
    monkeypatch.setattr(server, "CONVERSATIONS", {})
    return TestClient(server.app)


@pytest.fixture
def chat_id(client, tmp_path):
    chat_id = client.post("/api/conversations", json={"industry": "banking"}).json()["id"]
    (tmp_path / chat_id / "uploads" / "banks.csv").write_bytes(CSV.encode())
    return chat_id


def test_api_read_and_save(client, chat_id):
    url = f"/api/conversations/{chat_id}/sheets/uploads/banks.csv"
    data = client.get(url).json()
    ops = [{"op": "set", "cell": "B2", "value": "150"}]
    saved = client.post(url, json={"ops": ops, "base_version": data["version"]})
    assert saved.status_code == 200
    stale = client.post(url, json={"ops": ops, "base_version": data["version"]})
    assert stale.status_code == 409
    bad = client.post(url, json={"ops": [{"op": "x"}], "base_version": saved.json()["version"]})
    assert bad.status_code == 400
    assert client.get(url).json()["sheets"][0]["rows"][1] == ["Acme", "150"]


def test_api_review_a_sheet_proposal(client, chat_id):
    chat = server.CONVERSATIONS[chat_id]
    sheets.propose(
        chat,
        "uploads/banks.csv",
        [{"op": "set", "cell": "B2", "value": "150"}, {"op": "set", "cell": "B3", "value": "250"}],
    )
    [proposal] = client.get(f"/api/conversations/{chat_id}/proposals").json()
    assert proposal["kind"] == "sheet" and proposal["changes"] == ["B2: 100 → 150", "B3: 200 → 250"]
    url = f"/api/conversations/{chat_id}/proposals/{proposal['id']}/resolve"
    assert client.post(url, json={"accepted": [0]}).status_code == 200
    rows = client.get(f"/api/conversations/{chat_id}/sheets/uploads/banks.csv").json()["sheets"][0][
        "rows"
    ]
    assert rows[1:] == [["Acme", "150"], ["Beta", "200"]]


def test_api_message_with_a_sheet_open(client, chat_id, monkeypatch):
    from data_agent import agent

    seen = []

    def run_turn(conversation, text, files, document=None):
        seen.append(document)
        yield {"type": "answer", "text": "ok"}

    monkeypatch.setattr(agent, "run_turn", run_turn)
    response = client.post(
        f"/api/conversations/{chat_id}/messages",
        json={"text": "fix it", "document": "uploads/banks.csv"},
    )
    assert response.status_code == 200 and seen == ["uploads/banks.csv"]


def test_api_project_sheets(client):
    from data_agent import projects

    project_id = client.post("/api/projects", json={"name": "P", "industry": "banking"}).json()[
        "id"
    ]
    (projects.files_folder(project_id) / "plan.csv").write_text("a,b\n1,2\n")
    url = f"/api/projects/{project_id}/sheets/plan.csv"
    data = client.get(url).json()
    ops = [{"op": "set", "cell": "A2", "value": "9"}]
    assert client.post(url, json={"ops": ops, "base_version": data["version"]}).status_code == 200
    assert json.loads(json.dumps(client.get(url).json()["sheets"][0]["rows"])) == [
        ["a", "b"],
        ["9", "2"],
    ]


# ---- Formulas follow inserted and deleted rows and columns ------------------------------


@pytest.mark.parametrize(
    "formula, op, expected",
    [
        ("=SUM(B2:B9)", {"op": "insert_rows", "row": 5, "count": 2}, "=SUM(B2:B11)"),  # grows
        ("=SUM(B2:B3)", {"op": "insert_rows", "row": 5}, "=SUM(B2:B3)"),  # above: unchanged
        ("=B7*2", {"op": "insert_rows", "row": 5}, "=B8*2"),
        ("=$A$7+A$8", {"op": "insert_rows", "row": 5}, "=$A$8+A$9"),  # $ kept
        ("=B7*2", {"op": "delete_rows", "row": 7}, "=#REF!*2"),
        ("=SUM(B2:B9)", {"op": "delete_rows", "row": 3, "count": 2}, "=SUM(B2:B7)"),  # shrinks
        ("=SUM(C:C)", {"op": "insert_rows", "row": 1}, "=SUM(C:C)"),  # whole column
        ("=D2+C2", {"op": "insert_cols", "col": "C"}, "=E2+D2"),
        ("=SUM(A1:F1)", {"op": "delete_cols", "col": "B", "count": 2}, "=SUM(A1:D1)"),
        ("=Revenue*2", {"op": "insert_rows", "row": 1}, "=Revenue*2"),  # a defined name
    ],
)
def test_formulas_follow_moved_cells(conversation, formula, op, expected):
    book = openpyxl.Workbook()
    book.active.title = "S"
    book.active["Z50"] = formula
    file = conversation.workspace / "outputs" / "f.xlsx"
    book.save(file)
    sheets.apply(file, [op])
    moved = openpyxl.load_workbook(file)["S"]
    found = [c.value for row in moved.iter_rows() for c in row if isinstance(c.value, str)]
    assert found == [expected]


def test_other_sheets_formulas_follow_too(conversation, book_path):
    file = file_of(conversation, book_path)
    book = openpyxl.load_workbook(file)
    book["Notes"]["B1"] = "=Q1!B3+'Q1'!B2"
    book["Notes"]["B2"] = "=A1"  # its own sheet: not moved
    book.save(file)
    sheets.apply(file, [{"op": "insert_rows", "sheet": "Q1", "row": 2}])
    notes = openpyxl.load_workbook(file)["Notes"]
    assert notes["B1"].value == "=Q1!B4+'Q1'!B3"
    assert notes["B2"].value == "=A1"
    assert openpyxl.load_workbook(file)["Q1"]["B5"].value == "=SUM(B3:B4)"


def test_merged_cells_move(conversation):
    book = openpyxl.Workbook()
    book.active.merge_cells("A5:C5")
    file = conversation.workspace / "outputs" / "m.xlsx"
    book.save(file)
    sheets.apply(file, [{"op": "insert_rows", "row": 2, "count": 3}])
    assert [r.coord for r in openpyxl.load_workbook(file).active.merged_cells.ranges] == ["A8:C8"]


def test_structural_changes_name_their_sheet(conversation, book_path):
    described = sheets.apply(
        file_of(conversation, book_path), [{"op": "insert_rows", "row": 2}], dry_run=True
    )
    assert described["changes"] == ["Q1: Insert a row before row 2"]
