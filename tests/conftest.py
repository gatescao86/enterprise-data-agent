"""Shared test fixtures."""

import pytest

from data_agent import lookups, workspace
from data_agent.conversations import Conversation


@pytest.fixture
def work(tmp_path, monkeypatch):
    """A fresh workspace root in pytest's temp dir."""
    monkeypatch.setattr(workspace, "ROOT", tmp_path)
    return workspace.create("test-conversation")


@pytest.fixture
def conversation(work):
    return Conversation(id="test-conversation", workspace=work)


def entry(value, label=None, detail="", **extra):
    return {"value": value, "label": label or value, "detail": detail, **extra}


PICK_LISTS = {
    "built": "2027-01-01",
    "lists": {
        "bank": [
            entry(
                "Truist Bank (Charlotte, NC; RSSD 1)",
                "Truist Bank",
                "Charlotte, NC · $400.0B deposits",
            ),
            entry("United Community Bank", detail="Greenville, SC · $25.2B deposits"),
            entry(
                "United Community Bank (Chatham, IL; RSSD 3)",
                "United Community Bank",
                "Chatham, IL",
            ),
            entry("Synovus"),
            entry("Truist"),
        ],
        "state": [entry("Georgia"), entry("Kentucky")],
        "county": [
            entry(
                "Fulton County, Georgia (geoId/13121)", "Fulton County", "Georgia", state="Georgia"
            ),
            entry(
                "Jefferson County, Kentucky (geoId/21111)",
                "Jefferson County",
                "Kentucky",
                state="Kentucky",
            ),
        ],
        "ticker": [entry("TWLO"), entry("OKTA")],
        "lender": [entry("ROCKET MORTGAGE, LLC (LEI X)", "ROCKET MORTGAGE, LLC")],
        "mesh_condition": [entry("Obesity"), entry("Obesity, Morbid")],
        "mesh_intervention": [entry("Semaglutide"), entry("Liraglutide")],
    },
}


@pytest.fixture(autouse=True)
def pick_lists(monkeypatch):
    """A small snapshot of the workflow pick lists, in place of data/lookups.json."""
    monkeypatch.setattr(lookups, "_lists", PICK_LISTS)
    return PICK_LISTS
