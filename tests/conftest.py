"""Shared test fixtures."""

import pytest

from data_agent import workspace
from data_agent.conversations import Conversation


@pytest.fixture
def work(tmp_path, monkeypatch):
    """A fresh workspace root in pytest's temp dir."""
    monkeypatch.setattr(workspace, "ROOT", tmp_path)
    return workspace.create("test-conversation")


@pytest.fixture
def conversation(work):
    return Conversation(id="test-conversation", workspace=work)
