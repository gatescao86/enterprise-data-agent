"""Tests for conversation workspaces and run_sql(save_as=...). No Snowflake."""

from datetime import date
from decimal import Decimal

import pandas as pd
import pytest

from data_agent import tools, warehouse, workspace


def test_create_makes_data_and_outputs(work):
    assert work.name == "test-conversation"
    assert (work / "data").is_dir() and (work / "outputs").is_dir()


def test_each_conversation_gets_its_own_folder(tmp_path, monkeypatch):
    monkeypatch.setattr(workspace, "ROOT", tmp_path)
    assert workspace.create("a") != workspace.create("b")


def test_changed_outputs(work):
    (work / "outputs" / "old.png").write_bytes(b"1")
    before = workspace.snapshot_outputs(work)
    (work / "outputs" / "new.csv").write_text("x")
    assert workspace.changed_outputs(work, before) == ["outputs/new.csv"]


@pytest.mark.parametrize("name", ["../../.ssh/key", "Deposits", "a/b", "", "1st", "x" * 65])
def test_bad_dataset_names_are_rejected(work, name):
    with pytest.raises(ValueError, match="Invalid dataset name"):
        workspace.dataset_path(work, name)


def test_save_dataset_writes_typed_parquet(work):
    result = {
        "columns": ["DAY", "AMOUNT", "N"],
        "rows": [(date(2026, 6, 30), Decimal("1.50"), 3), (date(2025, 6, 30), None, 4)],
    }
    summary = workspace.save_dataset(work, "sales", result)

    df = pd.read_parquet(work / "data" / "sales.parquet")
    assert str(df["DAY"].dtype).startswith("datetime64")  # not strings
    assert df["AMOUNT"].dtype == "float64"  # not Decimal objects
    assert df["N"].dtype == "int64"
    assert summary.startswith("Saved 2 rows to data/sales.parquet")
    assert "AMOUNT (float64)" in summary


def test_run_sql_save_as_returns_summary_not_rows(monkeypatch, work):
    rows = [(i, i * 2) for i in range(1000)]
    monkeypatch.setattr(
        warehouse,
        "query",
        lambda sql, max_rows: {"columns": ["A", "B"], "rows": rows, "truncated": False},
    )
    output = tools.run_sql("SELECT a, b FROM t", save_as="numbers", work=work)
    assert "Saved 1000 rows" in output
    assert len(output.splitlines()) < 12  # a preview, not 1000 rows


def test_run_sql_checks_name_before_querying(monkeypatch, work):
    monkeypatch.setattr(warehouse, "query", lambda *a, **k: pytest.fail("query was run"))
    with pytest.raises(ValueError, match="Invalid dataset name"):
        tools.run_sql("SELECT 1", save_as="../escape", work=work)


def test_run_sql_refuses_too_many_rows_to_save(monkeypatch, work):
    monkeypatch.setattr(
        warehouse, "query", lambda sql, max_rows: {"columns": ["A"], "rows": [], "truncated": True}
    )
    with pytest.raises(ValueError, match="Aggregate or filter"):
        tools.run_sql("SELECT * FROM big", save_as="big", work=work)
