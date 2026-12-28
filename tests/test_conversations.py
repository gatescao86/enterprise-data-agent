"""Tests for saving conversations in SQLite (in pytest's temp folder)."""

from data_agent import conversations, workspace


def test_saved_conversation_loads_back(work):
    conversation = conversations.new()
    conversation.history = [{"role": "user", "content": "hi"}]
    conversation.turns = [{"question": "hi", "events": [{"type": "done"}]}]
    conversations.save(conversation)

    [loaded] = conversations.load_all()
    assert loaded.id == conversation.id
    assert loaded.created == conversation.created
    assert loaded.history == conversation.history
    assert loaded.turns == conversation.turns
    assert loaded.workspace == workspace.ROOT / conversation.id
    assert not loaded.lock.locked()


def test_saving_again_updates_the_same_row(work):
    conversation = conversations.new()
    conversations.save(conversation)
    conversation.turns.append({"question": "again", "events": []})
    conversations.save(conversation)

    [loaded] = conversations.load_all()
    assert loaded.turns == [{"question": "again", "events": []}]


def test_loaded_oldest_first(work):
    first, second = conversations.new(), conversations.new()
    second.created = first.created + 1
    conversations.save(second)
    conversations.save(first)

    assert [c.id for c in conversations.load_all()] == [first.id, second.id]


def test_nothing_saved_yet(work):
    assert conversations.load_all() == []


def test_project_id_is_saved(work):
    conversation = conversations.new(project_id="p1")
    conversations.save(conversation)
    [loaded] = conversations.load_all()
    assert loaded.project_id == "p1"
