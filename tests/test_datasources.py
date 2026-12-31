"""Tests for data sources: the catalog, the SQL check, the tools and the API."""

import pytest
from fastapi.testclient import TestClient

from data_agent import (
    agent,
    conversations,
    datasources,
    industries,
    semantic,
    server,
    tools,
    warehouse,
    workspace,
)
from data_agent.conversations import Conversation
from data_agent.datasources import Access

MAIN = "SNOWFLAKE_PUBLIC_DATA_FREE.PUBLIC_DATA_FREE"
PRICES = f"{MAIN}.STOCK_PRICE_TIMESERIES"


@pytest.fixture(autouse=True)
def main_schema(monkeypatch):
    monkeypatch.setattr(datasources, "MAIN_DATABASE", "SNOWFLAKE_PUBLIC_DATA_FREE")
    monkeypatch.setattr(datasources, "MAIN_SCHEMA", "PUBLIC_DATA_FREE")


def refused(access: Access, sql: str) -> str:
    with pytest.raises(ValueError) as error:
        access.check_sql(sql)
    return str(error.value)


# ---- The catalog -------------------------------------------------------------


def test_the_catalog_covers_every_semantic_model_once():
    placed = [d for c in datasources.catalog() for d in c["domains"]]
    assert sorted(placed) == sorted(semantic.domain_names())


def test_every_industry_lists_known_sources():
    known = datasources.by_id()
    for industry in industries.cached():
        assert industry["data_sources"]
        assert all(source in known for source in industry["data_sources"])


def write_catalog(tmp_path, text):
    path = tmp_path / "data_sources.yaml"
    path.write_text(text)
    return path


ENTRY = "- {{id: {id}, name: N, icon: i, domains: [{domains}]}}\n"


def test_a_model_in_no_category_is_an_error(tmp_path):
    path = write_catalog(tmp_path, ENTRY.format(id="a", domains="x"))
    with pytest.raises(ValueError, match="in no data source: y"):
        datasources.load(path, domains={"x", "y"})


def test_a_model_in_two_categories_is_an_error(tmp_path):
    text = ENTRY.format(id="a", domains="x") + ENTRY.format(id="b", domains="x")
    with pytest.raises(ValueError, match="domain x is in a and b"):
        datasources.load(write_catalog(tmp_path, text), domains={"x"})


def test_an_unknown_model_is_an_error(tmp_path):
    with pytest.raises(ValueError, match="no semantic model 'z'"):
        datasources.load(write_catalog(tmp_path, ENTRY.format(id="a", domains="z")), {"x"})


def test_an_industry_must_name_known_sources():
    with pytest.raises(ValueError, match="no data source 'nope'"):
        datasources.check_industry("banking", ["stock-prices", "nope"])
    with pytest.raises(ValueError, match="listed twice"):
        datasources.check_industry("banking", ["macro", "macro"])


# ---- Which category a table is in ----------------------------------------------


def test_tables_map_to_their_models_categories():
    assert datasources.categories_of(PRICES) == {"stock-prices"}
    assert datasources.categories_of(PRICES.lower()) == {"stock-prices"}
    # A point-in-time copy follows its table.
    assert datasources.categories_of(PRICES + "_PIT") == {"stock-prices"}
    # Left out of sec.yaml on purpose; listed in the catalog.
    assert datasources.categories_of(f"{MAIN}.SEC_HOLDING_FILING_INDEX") == {"ownership"}
    # Unlisted tables in a clinical database.
    assert datasources.categories_of("CLINICAL_TRIALS_RESEARCH_DATABASE.X.Y") == {"clinical-trials"}
    assert datasources.categories_of(f"{MAIN}.SOMETHING_NEW") == frozenset()


def test_a_shared_table_is_readable_while_any_of_its_categories_is_on():
    shared = f"{MAIN}.GEOGRAPHY_INDEX"
    assert len(datasources.categories_of(shared)) > 2
    assert Access(frozenset({"stock-prices", "reference"})).visible(shared)
    everything = frozenset(datasources.by_id())
    assert not Access(everything).visible(shared)


# ---- The SQL check ---------------------------------------------------------------

OFF = Access(frozenset({"stock-prices"}))


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM stock_price_timeseries",
        "select * from Stock_Price_Timeseries",
        'SELECT * FROM "SNOWFLAKE_PUBLIC_DATA_FREE"."PUBLIC_DATA_FREE"."STOCK_PRICE_TIMESERIES"',
        "SELECT * FROM public_data_free.stock_price_timeseries",
        "SELECT * FROM stock_price_timeseries_pit",
        "SELECT * FROM fx_rates_timeseries",
        "SELECT b.x FROM geography_index g JOIN stock_price_timeseries b ON 1 = 1",
        "SELECT * FROM (SELECT ticker FROM stock_price_timeseries) t",
        "SELECT 1 WHERE 'A' IN (SELECT ticker FROM stock_price_timeseries)",
        "WITH p AS (SELECT * FROM stock_price_timeseries) SELECT * FROM p",
        "SELECT 1 UNION ALL SELECT value FROM stock_price_timeseries",
        "DESCRIBE TABLE stock_price_timeseries",
    ],
)
def test_reading_a_table_that_is_off_is_refused(sql):
    assert "Stock Prices & FX, turned off for this chat" in refused(OFF, sql)


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM financial_institution_timeseries",
        "WITH stock_price_timeseries AS (SELECT 1 AS x) SELECT * FROM stock_price_timeseries",
        "SELECT 'stock_price_timeseries' AS t FROM geography_index -- stock_price_timeseries",
        "SELECT * FROM information_schema.tables",
        "SHOW TABLES LIKE 'STOCK%'",
        "SELECT 1",
    ],
)
def test_other_queries_are_allowed(sql):
    OFF.check_sql(sql)


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM IDENTIFIER('stock_price_timeseries')",
        "SELECT * FROM TABLE(RESULT_SCAN(LAST_QUERY_ID()))",
        "SELECT * FROM geography_index; SELECT * FROM stock_price_timeseries",
        "SELEC * FRM nowhere",
        "SELECT * FROM a.b.c.d",
        "SELECT * FROM @my_stage/file.csv",
        "SELECT SNOWFLAKE.CORTEX.SEARCH_PREVIEW($service, '{}')",
    ],
)
def test_queries_that_cant_be_verified_are_refused(sql):
    assert refused(OFF, sql).startswith("Couldn't verify")


def test_a_table_in_no_category_is_refused():
    assert "not in any data source" in refused(OFF, "SELECT * FROM something_new")


def test_search_preview_in_sql_checks_its_service():
    sql = (
        "SELECT SNOWFLAKE.CORTEX.SEARCH_PREVIEW("
        "'PUBMED_BIOMEDICAL_RESEARCH_CORPUS.OA_COMM.PUBMED_CKE', '{}')"
    )
    OFF.check_sql(sql)
    papers_off = Access(frozenset({"biomedical-literature"}))
    assert "Biomedical Literature" in refused(papers_off, sql)


# ---- The tools ---------------------------------------------------------------


@pytest.fixture
def restricted(work):
    return Conversation(id="test-conversation", workspace=work, disabled_sources=["stock-prices"])


def test_a_blocked_query_never_reaches_the_warehouse(monkeypatch, restricted):
    monkeypatch.setattr(warehouse, "query", lambda *a, **k: pytest.fail("query was run"))
    with pytest.raises(ValueError, match="turned off"):
        tools.run("run_sql", {"sql": "SELECT * FROM stock_price_timeseries"}, restricted)


def test_an_allowed_query_runs(monkeypatch, restricted):
    result = {"columns": ["N"], "rows": [(1,)], "truncated": False}
    monkeypatch.setattr(warehouse, "query", lambda *a, **k: result)
    sql = "SELECT COUNT(*) AS n FROM financial_institution_entities"
    assert tools.run("run_sql", {"sql": sql}, restricted) == "N\n1"


def test_load_domain_and_describe_table_refuse(monkeypatch, restricted):
    monkeypatch.setattr(warehouse, "query", lambda *a, **k: pytest.fail("query was run"))
    with pytest.raises(ValueError, match="markets domain"):
        tools.run("load_domain", {"name": "markets"}, restricted)
    assert "deposits" in tools.run("load_domain", {"name": "deposits"}, restricted)
    with pytest.raises(ValueError, match="turned off"):
        tools.run("describe_table", {"table_name": "STOCK_PRICE_TIMESERIES"}, restricted)


def test_list_tables_hides_tables_that_are_off(monkeypatch, restricted):
    names = ["STOCK_PRICE_TIMESERIES", "FX_RATES_TIMESERIES_PIT", "GEOGRAPHY_INDEX", "NEW_ONE"]
    rows = {"columns": ["TABLE_NAME"], "rows": [(n,) for n in names], "truncated": False}
    monkeypatch.setattr(warehouse, "list_tables", lambda: rows)
    assert tools.run("list_tables", {}, restricted) == "GEOGRAPHY_INDEX"
    everything_on = Conversation(id="c", workspace=restricted.workspace)
    assert tools.run("list_tables", {}, everything_on) == "\n".join(names)


def test_search_tools_refuse_when_their_source_is_off(monkeypatch, work):
    monkeypatch.setattr(warehouse, "search", lambda *a, **k: pytest.fail("search was run"))
    chat = Conversation(
        id="c", workspace=work, disabled_sources=["clinical-trials", "biomedical-literature"]
    )
    with pytest.raises(ValueError, match="Clinical Trials"):
        tools.run("search_clinical_trials", {"query": "GLP-1"}, chat)
    with pytest.raises(ValueError, match="Biomedical Literature"):
        tools.run("search_pubmed", {"query": "microbiome"}, chat)


def test_a_workflow_chat_is_never_restricted(monkeypatch, restricted):
    restricted.turns = [{"question": "run", "workflow": {"id": "w"}, "events": []}]
    assert datasources.access_for(restricted) is None
    result = {"columns": ["N"], "rows": [(1,)], "truncated": False}
    monkeypatch.setattr(warehouse, "query", lambda *a, **k: result)
    tools.run("run_sql", {"sql": "SELECT * FROM stock_price_timeseries"}, restricted)


def test_the_prompt_mentions_sources_only_when_some_are_off(restricted):
    assert "# Data sources turned off" in agent.system_prompt(restricted)
    assert "Stock Prices & FX (domains: markets)" in agent.system_prompt(restricted)
    restricted.disabled_sources = []
    assert "Data sources turned off" not in agent.system_prompt(restricted)


# ---- The API -------------------------------------------------------------------


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(workspace, "ROOT", tmp_path)
    monkeypatch.setattr(server, "CONVERSATIONS", {})

    def run_turn(conversation, text, files, document=None):
        yield {"type": "answer", "text": "ok"}

    monkeypatch.setattr(agent, "run_turn", run_turn)
    return TestClient(server.app)


def new_chat(client) -> str:
    return client.post("/api/conversations", json={"industry": "banking"}).json()["id"]


def test_industries_list_their_data_sources(client):
    banking = next(i for i in client.get("/api/industries").json() if i["id"] == "banking")
    first = banking["data_sources"][0]
    assert first == {"id": "bank-financials", "name": "Bank Financials", "icon": "bank"}


def test_a_message_saves_the_chats_sources(client):
    chat = new_chat(client)
    url = f"/api/conversations/{chat}"
    body = {"text": "hi", "disabled_sources": ["stock-prices", "weather"]}
    assert client.post(f"{url}/messages", json=body).status_code == 200
    # Kept in the industry's order.
    assert client.get(url).json()["disabled_sources"] == ["weather", "stock-prices"]
    assert conversations.load_all()[0].disabled_sources == ["weather", "stock-prices"]
    # Left out: unchanged.
    client.post(f"{url}/messages", json={"text": "again"})
    assert client.get(url).json()["disabled_sources"] == ["weather", "stock-prices"]


def test_a_source_the_industry_doesnt_offer_is_rejected(client):
    chat = new_chat(client)
    body = {"text": "hi", "disabled_sources": ["clinical-trials"]}
    assert client.post(f"/api/conversations/{chat}/messages", json=body).status_code == 422


def test_patch_changes_the_sources(client):
    chat = new_chat(client)
    url = f"/api/conversations/{chat}"
    response = client.patch(url, json={"disabled_sources": ["macro"]})
    assert response.json()["disabled_sources"] == ["macro"]
    assert client.get(url).json()["disabled_sources"] == ["macro"]
    server.CONVERSATIONS[chat].lock.acquire()
    try:
        assert client.patch(url, json={"disabled_sources": []}).status_code == 409
    finally:
        server.CONVERSATIONS[chat].lock.release()


def test_a_workflow_chat_has_no_source_setting(client):
    chat = new_chat(client)
    url = f"/api/conversations/{chat}"
    run = {"industry": "banking", "id": "branch-network-review", "title": "Review"}
    body = {"text": "run", "workflow": run, "disabled_sources": ["macro"]}
    assert client.post(f"{url}/messages", json=body).status_code == 422
    client.post(f"{url}/messages", json={"text": "run", "workflow": run})
    assert client.get(url).json()["workflow"] is True
    follow_up = {"text": "more", "disabled_sources": ["macro"]}
    assert client.post(f"{url}/messages", json=follow_up).status_code == 422
    assert client.patch(url, json={"disabled_sources": ["macro"]}).status_code == 422


def test_a_project_made_by_a_workflow_has_no_source_setting(client):
    url = "/api/industries/banking/workflows/branch-network-review/start"
    project_id = client.post(url, json={"inputs": {"bank": "Truist"}}).json()["project_id"]
    assert {p["id"]: p["workflow"] for p in client.get("/api/projects").json()} == {
        project_id: True
    }

    # Any chat in that project: no setting, and never restricted.
    chat = client.post("/api/conversations", json={"project_id": project_id}).json()["id"]
    assert client.get(f"/api/conversations/{chat}").json()["workflow"] is True
    body = {"text": "more", "disabled_sources": ["macro"]}
    assert client.post(f"/api/conversations/{chat}/messages", json=body).status_code == 422
    server.CONVERSATIONS[chat].disabled_sources = ["macro"]
    assert datasources.access_for(server.CONVERSATIONS[chat]) is None


def test_older_workflow_projects_are_recognized_by_their_instructions(client):
    from data_agent import projects

    skill = industries.find(industries.cached(), "banking", "branch-network-review")
    filled = industries.fill(skill, {"bank": "Truist"})
    older = projects.create("Branch review", "banking", filled["playbook"])
    mine = projects.create("Mine", "banking", "Focus on Georgia banks.")
    industries.mark_workflow_projects()
    assert projects.get(older.id).workflow == "branch-network-review"
    assert projects.get(mine.id).workflow is None
