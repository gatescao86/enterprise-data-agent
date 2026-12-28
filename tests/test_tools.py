"""Tests for the data tools, with the warehouse faked so nothing hits Snowflake."""

import pytest

from data_agent import tools, warehouse
from data_agent.conversations import Conversation


def fake_query(monkeypatch, result):
    """Make warehouse.query return `result` and record the SQL it was given."""
    calls = []

    def query(sql, params=(), max_rows=200):
        calls.append(sql)
        return result

    monkeypatch.setattr(warehouse, "query", query)
    return calls


def test_run_sql_formats_rows(monkeypatch):
    fake_query(
        monkeypatch,
        {
            "columns": ["CITY", "POP"],
            "rows": [("Paris", 2100000), ("Lyon", None)],
            "truncated": False,
        },
    )
    assert tools.run_sql("SELECT city, pop FROM cities") == (
        "CITY | POP\nParis | 2100000\nLyon | NULL"
    )


def test_run_sql_mentions_truncation(monkeypatch):
    fake_query(monkeypatch, {"columns": ["X"], "rows": [(1,), (2,)], "truncated": True})
    assert "only the first 2 rows" in tools.run_sql("select x from t")


def test_run_sql_handles_no_rows(monkeypatch):
    fake_query(monkeypatch, {"columns": ["X"], "rows": [], "truncated": False})
    assert "(no rows)" in tools.run_sql("WITH a AS (SELECT 1) SELECT * FROM a")


@pytest.mark.parametrize(
    "sql",
    ["DROP TABLE cities", "  delete from cities", "INSERT INTO t VALUES (1)", "", "   "],
)
def test_run_sql_blocks_non_read_queries(monkeypatch, sql):
    calls = fake_query(monkeypatch, {"columns": [], "rows": [], "truncated": False})
    with pytest.raises(ValueError, match="read-only"):
        tools.run_sql(sql)
    assert calls == []  # never sent to Snowflake


def test_describe_unknown_table_explains_what_to_do(monkeypatch):
    monkeypatch.setattr(
        warehouse, "describe_table", lambda name: {"columns": [], "rows": [], "truncated": False}
    )
    with pytest.raises(ValueError, match="list_tables"):
        tools.describe_table("NOPE")


def test_list_tables_returns_names_only(monkeypatch):
    monkeypatch.setattr(
        warehouse,
        "list_tables",
        lambda: {"columns": [], "rows": [("A", "VIEW", ""), ("B", "VIEW", "")], "truncated": False},
    )
    assert tools.list_tables() == "A\nB"


# ---- search tools ----


def fake_search(monkeypatch, rows):
    calls = []

    def search(service, text, columns, limit, filters=None):
        calls.append({"service": service, "text": text, "limit": limit, "filters": filters})
        return rows

    monkeypatch.setattr(warehouse, "search", search)
    return calls


def test_trial_search_keeps_the_best_chunk_per_trial(monkeypatch):
    rows = [
        {
            "NCT_ID": "NCT1",
            "BRIEF_TITLE": "A",
            "OVERALL_STATUS": "RECRUITING",
            "PHASES": '["PHASE3"]',
            "LEAD_SPONSOR": "Novo",
            "STUDY_URL": "u1",
            "CLINICALTRIALS_SEARCH_CHUNKS": "best  match " + "x" * 600,
        },
        {"NCT_ID": "NCT1", "BRIEF_TITLE": "A", "CLINICALTRIALS_SEARCH_CHUNKS": "second chunk"},
        {
            "NCT_ID": "NCT2",
            "BRIEF_TITLE": "B",
            "OVERALL_STATUS": "RECRUITING",
            "PHASES": "",
            "LEAD_SPONSOR": "Lilly",
            "STUDY_URL": "u2",
            "CLINICALTRIALS_SEARCH_CHUNKS": "other",
        },
    ]
    calls = fake_search(monkeypatch, rows)

    text = tools.search_clinical_trials(
        "obesity", trial_status=["RECRUITING", "NOT_YET_RECRUITING"], limit=5
    )

    assert text.startswith("2 trials")
    assert 'NCT1 | A | RECRUITING | phases ["PHASE3"] | Novo | u1' in text
    assert "second chunk" not in text
    assert "phases n/a" in text  # blank phases
    assert "match: best match xxx" in text and "…" in text  # excerpt trimmed
    assert calls[0]["limit"] == 15  # 3 chunks per wanted trial
    assert calls[0]["filters"] == {
        "@or": [
            {"@eq": {"OVERALL_STATUS": "RECRUITING"}},
            {"@eq": {"OVERALL_STATUS": "NOT_YET_RECRUITING"}},
        ]
    }


def test_trial_search_caps_the_limit_and_says_when_nothing_matched(monkeypatch):
    calls = fake_search(monkeypatch, [])
    assert tools.search_clinical_trials("nothing", limit=500) == "No matching trials."
    assert calls[0]["limit"] == tools.SEARCH_MAX_RESULTS * 3
    assert calls[0]["filters"] is None


def test_pubmed_search_leaves_out_retracted_papers(monkeypatch):
    rows = [
        {"PMID": "1", "TITLE": "Retracted", "IS_RETRACTED": "true", "CHUNK": "bad"},
        {
            "PMID": "2",
            "TITLE": "Good",
            "CITATION": "J. 2026",
            "ARTICLE_URL": "u",
            "IS_RETRACTED": "false",
            "CHUNK": "finding",
        },
        {"PMID": "2", "TITLE": "Good", "IS_RETRACTED": "false", "CHUNK": "another chunk"},
    ]
    calls = fake_search(monkeypatch, rows)

    text = tools.search_pubmed("semaglutide muscle", limit=3)

    assert text.startswith("1 papers")
    assert "Good | J. 2026 | PMID 2 | u" in text
    assert "Retracted" not in text and "another chunk" not in text
    assert calls[0]["service"] == tools.PUBMED_SERVICE


def test_search_tools_are_offered_and_run(monkeypatch, tmp_path):
    chat = Conversation(id="c1", workspace=tmp_path)
    names = [t["name"] for t in tools.definitions_for(chat)]
    assert {"search_clinical_trials", "search_pubmed"} <= set(names)
    fake_search(monkeypatch, [])
    assert tools.run("search_pubmed", {"step": 3, "query": "x"}, chat) == "No matching papers."


def test_a_tool_with_its_own_step_input_is_refused():
    tool = {
        "name": "bad",
        "input_schema": {"type": "object", "properties": {"step": {"type": "string"}}},
    }
    with pytest.raises(ValueError, match="own 'step'"):
        tools.with_step(tool)


def test_long_text_results_are_cut_by_size():
    chunk = "x" * 12_000
    result = {
        "columns": ["chunk_index", "chunk"],
        "rows": [(i, chunk) for i in range(5)],
        "truncated": False,
    }
    text = tools.format_result(result)
    assert len(text) <= tools.SQL_MAX_CHARS + 200
    assert text.count("x" * 12_000) == 2
    assert text.endswith("(only the first 2 rows are shown: the rest is too long)")


def test_one_huge_row_is_still_shown_in_part():
    result = {"columns": ["chunk"], "rows": [("y" * 100_000,)], "truncated": False}
    text = tools.format_result(result)
    assert text.startswith("chunk\n" + "y" * 100) and text.endswith(" …(cut)")
    assert len(text) <= tools.SQL_MAX_CHARS + 20


def test_short_results_are_unchanged():
    result = {"columns": ["a", "b"], "rows": [(1, None), (2, "z")], "truncated": True}
    assert (
        tools.format_result(result) == "a | b\n1 | NULL\n2 | z\n(only the first 2 rows are shown)"
    )
