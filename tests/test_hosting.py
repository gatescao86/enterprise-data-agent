"""Running without the optional clinical account, and the API's 404 for unknown routes."""

import pytest
from fastapi.testclient import TestClient

from data_agent import config, datasources, server, tools, warehouse, workspace
from data_agent.conversations import Conversation


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(workspace, "ROOT", tmp_path)
    monkeypatch.setattr(server, "CONVERSATIONS", {})
    return TestClient(server.app)


@pytest.fixture
def no_clinical(monkeypatch):
    monkeypatch.setenv("CLINICAL_SNOWFLAKE_ACCOUNT", "")


def test_without_clinical_account_its_search_tools_are_not_offered(no_clinical):
    names = {t["name"] for t in tools.definitions_for(Conversation(id="c", workspace=None))}
    assert "run_sql" in names
    assert not names & {"search_clinical_trials", "search_pubmed"}


def test_without_clinical_account_its_connection_refuses(no_clinical):
    with pytest.raises(RuntimeError, match="not set up on this server"):
        warehouse.connect("clinical")


def test_without_clinical_account_its_data_sources_are_hidden(no_clinical, client):
    assert datasources.unavailable() == {"clinical-trials", "biomedical-literature"}
    shown = {s["id"] for i in client.get("/api/industries").json() for s in i["data_sources"]}
    assert shown and not shown & {"clinical-trials", "biomedical-literature"}


def test_with_clinical_account_nothing_is_hidden(monkeypatch):
    monkeypatch.setenv("CLINICAL_SNOWFLAKE_ACCOUNT", "acct")
    assert datasources.unavailable() == set()
    names = {t["name"] for t in tools.definitions_for(Conversation(id="c", workspace=None))}
    assert "search_pubmed" in names


def test_unknown_api_routes_are_404(client):
    for method in ("get", "put", "post", "delete"):
        assert client.request(method, "/api/no-such-thing").status_code == 404


def test_hosted_mode_is_off_by_default(monkeypatch):
    monkeypatch.delenv("AUTH", raising=False)
    assert not config.hosted()
    monkeypatch.setenv("AUTH", "on")
    assert config.hosted()


# ---- Server credentials stay out of the model's reach -----------------------------


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT CURRENT_ACCOUNT()",
        "select current_user(), 1",
        "SELECT SYSTEM$ALLOWLIST()",
        "SHOW USERS",
        "show grants to role AGENT_RO",
        "SHOW INTEGRATIONS",
    ],
)
def test_queries_about_the_account_are_refused(sql):
    with pytest.raises(ValueError, match="server's Snowflake account"):
        tools.check_read_only(sql)


@pytest.mark.parametrize(
    "sql",
    ["SELECT CURRENT_DATE", "SELECT CURRENT_TIMESTAMP()", "SHOW TABLES", "SHOW TERSE VIEWS IN X"],
)
def test_ordinary_queries_pass(sql):
    tools.check_read_only(sql)


def test_errors_are_redacted(monkeypatch):
    monkeypatch.setenv("SNOWFLAKE_ACCOUNT", "AB12345-XY")
    monkeypatch.setenv("SNOWFLAKE_USER", "agent_svc")
    text = (
        "250001: Could not connect to ab12345-xy.snowflakecomputing.com as AGENT_SVC "
        "(request req_011CabcXYZ, key sk-ant-api03-secret)"
    )
    clean = tools.redact(text)
    for secret in ("ab12345", "AGENT_SVC", "req_011", "sk-ant", "secret"):
        assert secret.lower() not in clean.lower()
    assert "[Snowflake host]" in clean


def test_the_sandbox_gets_no_credentials(work):
    from data_agent import analysis

    command = " ".join(analysis.docker_command("x", work))
    assert "ANTHROPIC" not in command and "SNOWFLAKE" not in command
    assert "--network none" in command


def test_the_sandbox_runtime_is_configurable(work, monkeypatch):
    from data_agent import analysis

    assert "--runtime" not in analysis.docker_command("x", work)
    monkeypatch.setenv("SANDBOX_RUNTIME", "runsc")
    command = analysis.docker_command("x", work)
    assert command[command.index("--runtime") + 1] == "runsc"
