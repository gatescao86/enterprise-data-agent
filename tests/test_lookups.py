"""Tests for workflow pick lists: search, the API, and the check when a workflow starts."""

import pytest
from fastapi.testclient import TestClient

from data_agent import industries, lookups, server, workspace


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(workspace, "ROOT", tmp_path)
    monkeypatch.setattr(server, "CONVERSATIONS", {})
    return TestClient(server.app)


def labels(items):
    return [item["label"] for item in items]


def test_search_matches_every_word_prefix_first_then_list_order():
    assert labels(lookups.search("bank", "united")) == ["United Community Bank"] * 2
    assert lookups.search("bank", "united chatham")[0]["detail"] == "Chatham, IL"
    # "tru" is a prefix of both Truist Bank and Truist; list order breaks the tie.
    assert labels(lookups.search("bank", "tru")) == ["Truist Bank", "Truist"]
    assert labels(lookups.search("bank", ""))[:2] == ["Truist Bank", "United Community Bank"]
    assert lookups.search("bank", "nothing like it") == []


def test_counties_are_filtered_by_state_and_results_limited():
    assert labels(lookups.search("county", "", state="Georgia")) == ["Fulton County"]
    assert labels(lookups.search("bank", "", limit=2)) == ["Truist Bank", "United Community Bank"]
    assert lookups.search("nope") == []


def test_the_api(client):
    body = client.get("/api/lookups/state", params={"q": "geo"}).json()
    assert body == {
        "built": "2027-01-01",
        "items": [{"value": "Georgia", "label": "Georgia", "detail": ""}],
    }
    assert client.get("/api/lookups/planets").status_code == 404


def workflow(*inputs):
    return {"inputs": list(inputs)}


BANK = {"name": "bank", "label": "Bank", "list": "bank", "required": True}
STATE = {"name": "state", "label": "State", "list": "state"}
COUNTY = {"name": "county", "label": "County", "list": "county", "depends_on": "state"}
PEERS = {"name": "peers", "label": "Peers", "list": "bank", "multiple": True}
FOCUS = {"name": "focus", "label": "Focus", "options": ["Efficacy", "Dosing"], "multiple": True}


def test_picks_must_come_from_the_list():
    flow = workflow(BANK, STATE, COUNTY, PEERS, FOCUS)
    industries.check_picks(flow, {"bank": "Synovus", "state": "Georgia"})
    with pytest.raises(ValueError, match="Bank is required"):
        industries.check_picks(flow, {"state": "Georgia"})
    with pytest.raises(ValueError, match="Bank: pick a value from the list"):
        industries.check_picks(flow, {"bank": "First National"})


def test_a_county_must_be_in_the_chosen_state():
    flow = workflow(BANK, STATE, COUNTY)
    fulton = "Fulton County, Georgia (geoId/13121)"
    industries.check_picks(flow, {"bank": "Synovus", "state": "Georgia", "county": fulton})
    with pytest.raises(ValueError, match="County: pick one in Kentucky"):
        industries.check_picks(flow, {"bank": "Synovus", "state": "Kentucky", "county": fulton})


def test_multiple_picks_are_checked_one_by_one():
    flow = workflow(BANK, PEERS, FOCUS)
    industries.check_picks(
        flow, {"bank": "Synovus", "peers": "Truist | Synovus", "focus": "Efficacy | Dosing"}
    )
    with pytest.raises(ValueError, match="Peers: pick a value"):
        industries.check_picks(flow, {"bank": "Synovus", "peers": "Truist | Nobody"})
    with pytest.raises(ValueError, match="Focus: pick a value"):
        industries.check_picks(flow, {"bank": "Synovus", "focus": "Efficacy | Vibes"})
    with pytest.raises(ValueError, match="at most 5"):
        industries.check_picks(flow, {"bank": "Synovus", "peers": " | ".join(["Truist"] * 6)})


def test_long_multiple_values_are_not_cut_short():
    flow = {
        "inputs": [PEERS],
        "project_name": "{peers}",
        "prompt": "{peers}",
        "playbook": "{peers}",
    }
    peers = " | ".join(["Truist Bank (Charlotte, NC; RSSD 1)"] * 5)
    assert industries.fill(flow, {"peers": peers})["prompt"] == peers


def test_starting_a_workflow_refuses_unlisted_values(client):
    url = "/api/industries/banking/workflows/branch-network-review/start"
    response = client.post(url, json={"inputs": {"bank": "First National"}})
    assert response.status_code == 422
    assert response.json()["detail"] == "Bank: pick a value from the list"
    assert client.post(url, json={"inputs": {"bank": "Synovus"}}).status_code == 200


def test_every_skill_uses_known_lists():
    for industry in industries.load():
        for flow in industry["workflows"]:
            names = {item["name"] for item in flow["inputs"]}
            for item in flow["inputs"]:
                assert item.get("list", "bank") in lookups.names(), (flow["id"], item["name"])
                assert item.get("depends_on", next(iter(names))) in names


def test_the_snapshot_has_every_list():
    import json

    snapshot = json.loads(lookups.SNAPSHOT.read_text())
    assert set(snapshot["lists"]) == lookups.names()
    assert all(len(items) > 50 for name, items in snapshot["lists"].items() if name != "state")
    assert len(snapshot["lists"]["state"]) == 51


@pytest.mark.parametrize(
    ("raw", "clean"),
    [
        ("JPMorgan Chase Bank, National Association", "JPMorgan Chase Bank"),
        ("ROCKET MORTGAGE, LLC", "Rocket Mortgage"),
        ("APPLE INC.", "Apple"),
        ("WELLS FARGO & COMPANY", "Wells Fargo"),
        ("PNC BANK N A", "PNC Bank"),
        ("THE HUNTINGTON NATIONAL BANK", "Huntington National Bank"),
        ("USAA FEDERAL SAVINGS BANK", "USAA Federal Savings Bank"),
        ("BANK OF NEW YORK MELLON CORP", "Bank of New York Mellon"),
        ("AT&T INC.", "AT&T"),
        ("BLACKROCK, INC.", "BlackRock"),
        ("HSBC HOLDINGS PLC", "HSBC Holdings"),
        ("CHO HUNG BANK /FI", "Cho Hung Bank"),
        ("Bank of China", "Bank of China"),
        ("LLC", "LLC"),  # never cleaned to nothing
    ],
)
def test_names_are_cleaned(raw, clean):
    assert lookups.clean_name(raw) == clean
