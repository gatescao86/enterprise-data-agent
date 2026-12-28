"""Tests for documents in the side pane: reading, saving, and the agent's proposals."""

import pytest
from fastapi.testclient import TestClient

from data_agent import agent, documents, projects, server, tools, workspace
from data_agent.conversations import Conversation

MEMO = "# Memo\n\nDeposits grew 5%.\n\n## Risks\n\nRates may fall.\n"


@pytest.fixture
def memo(conversation):
    (conversation.workspace / "outputs" / "memo.md").write_text(MEMO)
    return "outputs/memo.md"


@pytest.fixture
def project_chat(work):
    project = projects.create("Review")
    (projects.files_folder(project.id) / "brief.md").write_text("Old brief.\n")
    return Conversation(id="test-conversation", workspace=work, project_id=project.id)


# ---- Finding, reading, saving ----------------------------------------------------


def test_read_and_save_round_trip(conversation, memo):
    file = documents.in_chat(conversation, memo)
    doc = documents.read(file)
    assert doc["text"] == MEMO
    new_version = documents.write(file, "# Memo\n\nShorter.\n", doc["version"])
    assert file.read_text() == "# Memo\n\nShorter.\n"
    assert new_version == documents.version("# Memo\n\nShorter.\n") != doc["version"]


def test_a_stale_save_is_refused(conversation, memo):
    file = documents.in_chat(conversation, memo)
    old = documents.read(file)["version"]
    documents.write(file, "Someone else's change.\n", old)
    with pytest.raises(documents.Changed):
        documents.write(file, "My change.\n", old)
    assert file.read_text() == "Someone else's change.\n"


@pytest.mark.parametrize(
    "path",
    [
        "outputs/data.csv",  # not a document
        "uploads/memo.md",  # uploads are the user's originals, read-only
        "outputs/../../memo.md",
        "/etc/passwd.md",
        "outputs/missing.md",
        "project/brief.md",  # not a project chat
    ],
)
def test_only_documents_in_outputs_or_project(conversation, memo, path):
    (conversation.workspace / "outputs" / "data.csv").write_text("a,b\n")
    (conversation.workspace / "uploads" / "memo.md").write_text("x")
    assert documents.in_chat(conversation, path) is None


def test_project_documents_in_a_project_chat(project_chat):
    file = documents.in_chat(project_chat, "project/brief.md")
    assert documents.read(file)["text"] == "Old brief.\n"


# ---- Proposals -----------------------------------------------------------------


def test_a_proposal_leaves_the_file_alone(conversation, memo):
    count = documents.propose(conversation, memo, [{"old_text": "grew 5%", "new_text": "grew 6%"}])
    assert count == 1
    assert (conversation.workspace / memo).read_text() == MEMO
    [proposal] = documents.pending(conversation.id)
    assert proposal.base_text == MEMO
    assert proposal.proposed_text == MEMO.replace("grew 5%", "grew 6%")


@pytest.mark.parametrize(
    "edits, message",
    [
        ([{"old_text": "Inflation", "new_text": "x"}], "isn't in the document"),
        ([{"old_text": "\n\n", "new_text": "x"}], "appears 3 times"),
        # a good edit followed by a bad one: neither is kept
        (
            [{"old_text": "grew", "new_text": "rose"}, {"old_text": "nope", "new_text": "x"}],
            "Edit 2",
        ),
        ([{"old_text": "", "new_text": "x"}], "empty"),
        ([], "at least one"),
    ],
)
def test_bad_edits_are_refused_whole(conversation, memo, edits, message):
    with pytest.raises(ValueError, match=message):
        documents.propose(conversation, memo, edits)
    assert documents.pending(conversation.id) == []


def test_later_edits_add_to_the_pending_proposal(conversation, memo):
    documents.propose(conversation, memo, [{"old_text": "grew 5%", "new_text": "grew 6%"}])
    count = documents.propose(
        conversation, memo, [{"old_text": "Rates may fall.", "new_text": "Rates may fall fast."}]
    )
    assert count == 2
    [proposal] = documents.pending(conversation.id)
    assert "grew 6%" in proposal.proposed_text and "fall fast" in proposal.proposed_text
    assert proposal.base_text == MEMO


def test_resolve_writes_the_accepted_text(conversation, memo):
    documents.propose(conversation, memo, [{"old_text": "grew 5%", "new_text": "grew 6%"}])
    [proposal] = documents.pending(conversation.id)
    documents.resolve(conversation, proposal, "# Memo\n\nAccepted.\n")
    assert (conversation.workspace / memo).read_text() == "# Memo\n\nAccepted.\n"
    assert documents.get(proposal.id).status == "resolved"
    assert documents.pending(conversation.id) == []


def test_reject_all_leaves_the_file_alone(conversation, memo):
    documents.propose(conversation, memo, [{"old_text": "grew 5%", "new_text": "grew 6%"}])
    [proposal] = documents.pending(conversation.id)
    assert documents.resolve(conversation, proposal, None) is None
    assert (conversation.workspace / memo).read_text() == MEMO
    assert documents.get(proposal.id).status == "discarded"


def test_resolve_after_the_file_changed_is_refused(conversation, memo):
    documents.propose(conversation, memo, [{"old_text": "grew 5%", "new_text": "grew 6%"}])
    [proposal] = documents.pending(conversation.id)
    (conversation.workspace / memo).write_text("Changed meanwhile.\n")
    with pytest.raises(documents.Changed):
        documents.resolve(conversation, proposal, "Accepted.\n")
    assert (conversation.workspace / memo).read_text() == "Changed meanwhile.\n"


def test_a_proposal_on_a_changed_file_starts_again(conversation, memo):
    documents.propose(conversation, memo, [{"old_text": "grew 5%", "new_text": "grew 6%"}])
    (conversation.workspace / memo).write_text("Deposits fell.\n")
    documents.propose(conversation, memo, [{"old_text": "fell", "new_text": "dropped"}])
    [proposal] = documents.pending(conversation.id)
    assert proposal.base_text == "Deposits fell.\n"
    assert proposal.proposed_text == "Deposits dropped.\n"


# ---- The tool and the agent ----------------------------------------------------


def test_edit_document_tool_proposes(conversation, memo):
    output = tools.run(
        "edit_document",
        {"step": 2, "path": memo, "edits": [{"old_text": "grew 5%", "new_text": "grew 6%"}]},
        conversation,
    )
    assert "Proposed 1 change(s) to outputs/memo.md" in output
    assert len(documents.pending(conversation.id)) == 1


def test_edit_document_refuses_project_paths_outside_a_project(conversation):
    with pytest.raises(ValueError, match="No document at project/brief.md"):
        tools.run(
            "edit_document",
            {"path": "project/brief.md", "edits": [{"old_text": "a", "new_text": "b"}]},
            conversation,
        )


def test_edit_document_is_offered_with_a_step(conversation):
    [tool] = [t for t in tools.definitions_for(conversation) if t["name"] == "edit_document"]
    assert "step" in tool["input_schema"]["properties"]


def test_the_open_document_is_named_in_the_question(conversation, monkeypatch):
    monkeypatch.setattr(agent, "agent_loop", lambda conversation: iter(()))
    list(agent.run_turn(conversation, "Make it shorter", [], "outputs/memo.md"))
    question = conversation.history[-1]["content"]
    assert question.startswith("[I have outputs/memo.md open in the side pane")
    assert question.endswith("Make it shorter")


# ---- The web API ---------------------------------------------------------------


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(workspace, "ROOT", tmp_path)
    monkeypatch.setattr(server, "CONVERSATIONS", {})
    return TestClient(server.app)


@pytest.fixture
def chat_id(client, tmp_path):
    chat_id = client.post("/api/conversations", json={"industry": "banking"}).json()["id"]
    (tmp_path / chat_id / "outputs" / "memo.md").write_text(MEMO)
    (tmp_path / chat_id / "outputs" / "data.csv").write_text("a\n")
    return chat_id


def test_api_read_and_save(client, chat_id):
    url = f"/api/conversations/{chat_id}/documents/outputs/memo.md"
    doc = client.get(url).json()
    assert doc["text"] == MEMO
    saved = client.put(url, json={"text": "New.\n", "base_version": doc["version"]})
    assert saved.status_code == 200
    stale = client.put(url, json={"text": "Mine.\n", "base_version": doc["version"]})
    assert stale.status_code == 409
    assert client.get(url).json()["text"] == "New.\n"


@pytest.mark.parametrize("path", ["outputs/data.csv", "outputs/missing.md", "uploads/x.md"])
def test_api_refuses_what_isnt_a_document(client, chat_id, path):
    assert client.get(f"/api/conversations/{chat_id}/documents/{path}").status_code == 404


def test_api_project_documents(client, tmp_path):
    project_id = client.post("/api/projects", json={"name": "P", "industry": "banking"}).json()[
        "id"
    ]
    (projects.files_folder(project_id) / "brief.md").write_text("Brief.\n")
    url = f"/api/projects/{project_id}/documents/brief.md"
    doc = client.get(url).json()
    assert (
        client.put(url, json={"text": "Better.\n", "base_version": doc["version"]}).status_code
        == 200
    )
    assert client.get(url).json()["text"] == "Better.\n"
    assert client.get(f"/api/projects/{project_id}/documents/../x.md").status_code == 404


def test_api_review_a_proposal(client, chat_id):
    chat = server.CONVERSATIONS[chat_id]
    documents.propose(chat, "outputs/memo.md", [{"old_text": "grew 5%", "new_text": "grew 6%"}])
    [proposal] = client.get(f"/api/conversations/{chat_id}/proposals").json()
    assert proposal["path"] == "outputs/memo.md"
    url = f"/api/conversations/{chat_id}/proposals/{proposal['id']}/resolve"
    assert client.post(url, json={"text": "Accepted.\n"}).status_code == 200
    assert client.post(url, json={"text": "Again.\n"}).status_code == 409
    assert client.get(f"/api/conversations/{chat_id}/proposals").json() == []
    doc = client.get(f"/api/conversations/{chat_id}/documents/outputs/memo.md").json()
    assert doc["text"] == "Accepted.\n"


def test_api_message_with_a_document(client, chat_id, monkeypatch):
    seen = []

    def run_turn(conversation, text, files, document=None):
        seen.append(document)
        yield {"type": "answer", "text": "ok"}

    monkeypatch.setattr(agent, "run_turn", run_turn)
    url = f"/api/conversations/{chat_id}/messages"
    ok = client.post(url, json={"text": "shorter", "document": "outputs/memo.md"})
    assert ok.status_code == 200 and seen == ["outputs/memo.md"]
    assert client.post(url, json={"text": "x", "document": "outputs/missing.md"}).status_code == 400


def test_api_waits_while_the_agent_answers(client, chat_id):
    url = f"/api/conversations/{chat_id}/documents/outputs/memo.md"
    version = client.get(url).json()["version"]
    chat = server.CONVERSATIONS[chat_id]
    documents.propose(chat, "outputs/memo.md", [{"old_text": "grew 5%", "new_text": "grew 6%"}])
    [proposal] = documents.pending(chat_id)
    with chat.lock:
        assert client.put(url, json={"text": "x", "base_version": version}).status_code == 423
        resolve = f"/api/conversations/{chat_id}/proposals/{proposal.id}/resolve"
        assert client.post(resolve, json={"text": None}).status_code == 423
    assert client.get(url).json()["text"] == MEMO
