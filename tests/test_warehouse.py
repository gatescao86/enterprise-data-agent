"""Tests for warehouse.query, with Snowflake replaced by a fake connection."""

import json

import pytest

from data_agent import warehouse


class FakeCursor:
    """Pretends to be a Snowflake cursor holding 5 rows."""

    description = [("ID",), ("NAME",)]

    def __init__(self, rows=None):
        self.executed = None
        self.rows = rows if rows is not None else [(i, f"row{i}") for i in range(5)]

    def execute(self, sql, params):
        self.executed = (sql, params)

    def fetchmany(self, n):
        return self.rows[:n]

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass


class FakeConnection:
    def __init__(self, rows=None):
        self.cur = FakeCursor(rows)
        self.used = []  # the connection names asked for

    def cursor(self):
        return self.cur

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass


def use_fake_snowflake(monkeypatch, rows=None):
    conn = FakeConnection(rows)

    def connect(connection="main"):
        conn.used.append(connection)
        return conn

    monkeypatch.setattr(warehouse, "connect", connect)
    return conn


def test_query_returns_columns_and_rows(monkeypatch):
    use_fake_snowflake(monkeypatch)
    result = warehouse.query("SELECT ...", max_rows=10)
    assert result["columns"] == ["ID", "NAME"]
    assert len(result["rows"]) == 5
    assert result["truncated"] is False


def test_query_flags_truncation(monkeypatch):
    use_fake_snowflake(monkeypatch)
    result = warehouse.query("SELECT ...", max_rows=3)
    assert len(result["rows"]) == 3
    assert result["truncated"] is True


def test_describe_table_passes_name_as_parameter(monkeypatch):
    conn = use_fake_snowflake(monkeypatch)
    warehouse.describe_table("orders")
    sql, params = conn.cur.executed
    assert params == ("ORDERS",)  # bound safely, and upper-cased like Snowflake stores it
    assert "%s" in sql  # a placeholder, not the name pasted into the SQL


def test_queries_go_to_the_account_that_has_the_database(monkeypatch):
    conn = use_fake_snowflake(monkeypatch)
    warehouse.query("SELECT * FROM SNOWFLAKE_PUBLIC_DATA_FREE.PUBLIC_DATA_FREE.X")
    warehouse.query("select count(*) from clinical_trials_research_database.share.studies")
    warehouse.query("SELECT 1")
    assert conn.used == ["main", "clinical", "main"]


def test_one_query_cannot_use_both_accounts():
    sql = (
        "SELECT * FROM CLINICAL_TRIALS_RESEARCH_DATABASE.SHARE.STUDY_SITES s "
        "JOIN SNOWFLAKE_PUBLIC_DATA_FREE.PUBLIC_DATA_FREE.GEOGRAPHY_INDEX g ON TRUE"
    )
    with pytest.raises(ValueError, match="different Snowflake accounts"):
        warehouse.connection_for(sql)


def test_a_name_that_only_contains_a_database_name_is_not_routed():
    assert (
        warehouse.connection_for("SELECT * FROM MY_CLINICAL_TRIALS_RESEARCH_DATABASE_COPY")
        == "main"
    )


def test_describe_table_takes_a_full_name(monkeypatch):
    conn = use_fake_snowflake(monkeypatch)
    warehouse.describe_table('clinical_trials_research_database."SHARE".studies')
    sql, params = conn.cur.executed
    assert "CLINICAL_TRIALS_RESEARCH_DATABASE.information_schema.columns" in sql
    assert params == ("SHARE", "STUDIES")
    assert conn.used == ["clinical"]


@pytest.mark.parametrize("name", ["a.b", "x; DROP TABLE y", "db.schema.t-1", ""])
def test_describe_table_refuses_odd_names(name):
    with pytest.raises(ValueError, match="Give a table name"):
        warehouse.describe_table(name)


def test_search_sends_the_request_and_returns_results(monkeypatch):
    payload = json.dumps({"results": [{"NCT_ID": "NCT1"}], "request_id": "r"})
    conn = use_fake_snowflake(monkeypatch, rows=[(payload,)])
    service = "CLINICAL_TRIALS_RESEARCH_DATABASE.CT.CLINICAL_TRIALS_SEARCH_SERVICE"

    results = warehouse.search(service, "obesity", ["NCT_ID"], 5, {"@eq": {"SEX": "ALL"}})

    assert results == [{"NCT_ID": "NCT1"}]
    sql, (sent_service, request) = conn.cur.executed
    assert "SEARCH_PREVIEW(%s, %s)" in sql
    assert sent_service == service
    assert json.loads(request) == {
        "query": "obesity",
        "columns": ["NCT_ID"],
        "limit": 5,
        "filter": {"@eq": {"SEX": "ALL"}},
    }
    assert conn.used == ["clinical"]
