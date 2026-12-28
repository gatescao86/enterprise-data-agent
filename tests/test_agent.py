"""Tests for the agent loop, with Claude replaced by scripted fake replies.

monkeypatch swaps llm.stream for a function that returns pre-written responses
in order, and swaps tools.run for a tiny fake tool, so we can check exactly
how the loop behaves without the API or a Snowflake connection.
"""

import base64
import json
from types import SimpleNamespace

import pytest
from anthropic.types import TextBlock, ToolUseBlock
from test_project_tools import make_pdf

from data_agent import agent, llm, tools


def text(t):
    return TextBlock(type="text", text=t)


def tool_use(id, name, input):
    return ToolUseBlock(type="tool_use", id=id, name=name, input=input)


def reply(stop_reason, *blocks):
    return SimpleNamespace(stop_reason=stop_reason, content=list(blocks))


def fake_claude(monkeypatch, *replies, deltas=()):
    """Make llm.stream return these replies one by one.

    Like the real one, it is a generator: it yields `deltas` as text_delta
    events (none by default, to keep the other tests short), then returns.
    Returns a list that records each call's tool_choice and last message.
    """
    queue = list(replies)
    calls = []

    def stream(messages, system, tools, tool_choice=None):
        calls.append({"tool_choice": tool_choice, "last": json.loads(json.dumps(messages[-1]))})
        for piece in deltas:
            yield {"type": "text_delta", "text": piece}
        return queue.pop(0)

    monkeypatch.setattr(llm, "stream", stream)
    return calls


def ask(conversation, question):
    """Run one turn and collect all its events."""
    return list(agent.run_turn(conversation, question))


def test_answer_without_tools(monkeypatch, conversation):
    fake_claude(monkeypatch, reply("end_turn", text("Hello!")))

    assert ask(conversation, "hi") == [{"type": "answer", "text": "Hello!"}]
    assert len(conversation.history) == 2  # question + answer


def test_text_is_streamed_then_the_answer_follows(monkeypatch, conversation):
    fake_claude(monkeypatch, reply("end_turn", text("Hello there!")), deltas=["Hello", " there!"])

    assert ask(conversation, "hi") == [
        {"type": "text_delta", "text": "Hello"},
        {"type": "text_delta", "text": " there!"},
        {"type": "answer", "text": "Hello there!"},
    ]


def test_stopping_while_text_streams_rolls_back(monkeypatch, conversation):
    """Like pressing Stop while Claude is still writing."""
    fake_claude(monkeypatch, reply("end_turn", text("never finished")), deltas=["Hel", "lo"])

    events = agent.run_turn(conversation, "hi")
    assert next(events) == {"type": "text_delta", "text": "Hel"}
    events.close()

    assert conversation.history == []


def test_tool_call_events_and_history(monkeypatch, conversation):
    monkeypatch.setattr(tools, "run", lambda name, tool_input, conversation: 42)
    fake_claude(
        monkeypatch,
        reply("tool_use", tool_use("t1", "run_sql", {"sql": "SELECT 6 * 7"})),
        reply("end_turn", text("6 x 7 = 42")),
    )
    events = ask(conversation, "What is 6 x 7?")

    assert events == [
        {"type": "tool_start", "id": "t1", "name": "run_sql", "input": {"sql": "SELECT 6 * 7"}},
        {
            "type": "tool_end",
            "id": "t1",
            "name": "run_sql",
            "ok": True,
            "output": "42",
            "artifacts": [],
        },
        {"type": "answer", "text": "6 x 7 = 42"},
    ]
    # user question, assistant tool call, user tool result, assistant answer
    history = conversation.history
    assert [m["role"] for m in history] == ["user", "assistant", "user", "assistant"]
    assert history[2]["content"] == [
        {"type": "tool_result", "tool_use_id": "t1", "content": "42", "is_error": False}
    ]
    # Claude's replies are stored as plain dicts, so the history can be saved.
    assert history[1]["content"] == [
        {"type": "tool_use", "id": "t1", "name": "run_sql", "input": {"sql": "SELECT 6 * 7"}}
    ]
    assert json.loads(json.dumps(history)) == history


def test_parallel_tool_calls_share_one_message(monkeypatch, conversation):
    monkeypatch.setattr(
        tools, "run", lambda name, tool_input, conversation: tool_input["table_name"].lower()
    )
    fake_claude(
        monkeypatch,
        reply(
            "tool_use",
            tool_use("t1", "describe_table", {"table_name": "ORDERS"}),
            tool_use("t2", "describe_table", {"table_name": "CUSTOMERS"}),
        ),
        reply("end_turn", text("Both described.")),
    )
    ask(conversation, "Describe ORDERS and CUSTOMERS")

    results = conversation.history[2]["content"]
    assert [r["tool_use_id"] for r in results] == ["t1", "t2"]
    assert [r["content"] for r in results] == ["orders", "customers"]


def test_tool_errors_go_back_to_claude(monkeypatch, conversation):
    def broken_tool(name, tool_input, conversation):
        raise ValueError("table does not exist")

    monkeypatch.setattr(tools, "run", broken_tool)
    fake_claude(
        monkeypatch,
        reply("tool_use", tool_use("t1", "run_sql", {"sql": "SELECT * FROM nope"})),
        reply("end_turn", text("That table doesn't exist.")),
    )
    events = ask(conversation, "What's in nope?")

    assert events[1]["ok"] is False
    result = conversation.history[2]["content"][0]
    assert result["is_error"] is True
    assert result["content"] == "Error: table does not exist"


def test_new_outputs_are_reported_as_artifacts(monkeypatch, conversation):
    def make_chart(name, tool_input, conversation):
        (conversation.workspace / "outputs" / "chart.png").write_bytes(b"png")
        return "done"

    monkeypatch.setattr(tools, "run", make_chart)
    fake_claude(
        monkeypatch,
        reply("tool_use", tool_use("t1", "run_python", {"code": "..."})),
        reply("end_turn", text("Here is the chart.")),
    )
    events = ask(conversation, "Chart it")

    assert events[1]["artifacts"] == ["outputs/chart.png"]


def test_tools_get_the_conversation_workspace(monkeypatch, conversation):
    seen = []
    monkeypatch.setattr(
        tools, "run", lambda name, tool_input, conversation: seen.append(conversation)
    )
    fake_claude(
        monkeypatch,
        reply("tool_use", tool_use("t1", "run_python", {"code": "..."})),
        reply("end_turn", text("ok")),
    )
    ask(conversation, "go")
    assert seen == [conversation]


def test_answers_without_tools_at_the_step_limit(monkeypatch, conversation):
    monkeypatch.setattr(tools, "run", lambda name, tool_input, conversation: "ORDERS")
    endless = reply("tool_use", tool_use("t1", "list_tables", {}))
    final = reply("end_turn", text("Found ORDERS; the chart is not done."))
    calls = fake_claude(monkeypatch, *[endless] * agent.MAX_STEPS, final)

    events = ask(conversation, "loop forever")

    assert events[-1] == {"type": "answer", "text": "Found ORDERS; the chart is not done."}
    # The extra call had tools switched off, and the note rode along with the
    # last tool results (one user message, so roles still alternate).
    assert len(calls) == agent.MAX_STEPS + 1
    assert all(c["tool_choice"] is None for c in calls[:-1])
    assert calls[-1]["tool_choice"] == {"type": "none"}
    last = calls[-1]["last"]
    assert last["role"] == "user"
    assert [b["type"] for b in last["content"]] == ["tool_result", "text"]
    assert last["content"][-1]["text"] == agent.STEP_LIMIT_NOTE
    history = conversation.history
    roles = ["user"] + ["assistant", "user"] * agent.MAX_STEPS + ["assistant"]
    assert [m["role"] for m in history] == roles
    assert history[-1]["content"] == [{"type": "text", "text": events[-1]["text"]}]


def test_step_limit_falls_back_to_a_stop_message(monkeypatch, conversation):
    monkeypatch.setattr(tools, "run", lambda name, tool_input, conversation: "ORDERS")
    endless = reply("tool_use", tool_use("t1", "list_tables", {}))
    fake_claude(monkeypatch, *[endless] * agent.MAX_STEPS, reply("end_turn"))

    answer = ask(conversation, "loop forever")[-1]["text"]

    assert "limit" in answer
    # Stored as text, so the next turn's history is still valid.
    stored = {"role": "assistant", "content": [{"type": "text", "text": answer}]}
    assert conversation.history[-1] == stored


# ---- Rollback: a failed turn must leave the history as it was --------------


def test_api_error_rolls_back_the_turn(monkeypatch, conversation):
    fake_claude(monkeypatch, reply("end_turn", text("first answer")))
    ask(conversation, "first question")
    before = list(conversation.history)

    def overloaded(messages, system, tools):
        raise RuntimeError("API overloaded")

    monkeypatch.setattr(llm, "stream", overloaded)
    events = ask(conversation, "second question")

    assert events == [{"type": "error", "message": "RuntimeError: API overloaded"}]
    assert conversation.history == before


def test_stopping_mid_turn_rolls_back(monkeypatch, conversation):
    """Like a browser disconnecting while a tool runs."""
    monkeypatch.setattr(tools, "run", lambda name, tool_input, conversation: "ok")
    fake_claude(monkeypatch, reply("tool_use", tool_use("t1", "list_tables", {})))

    events = agent.run_turn(conversation, "question")
    assert next(events)["type"] == "tool_start"
    events.close()  # stop listening: Python raises GeneratorExit inside run_turn

    assert conversation.history == []


def test_unknown_tool_raises(conversation):
    with pytest.raises(ValueError, match="Unknown tool"):
        tools.run("rm_rf", {}, conversation)


@pytest.mark.parametrize(
    "name, tool_input",
    [
        ("run_sql", {"sql": "SELECT 1", "work": "/etc"}),
        ("run_python", {"code": "1", "conversation": "other"}),
        ("save_to_project", {"path": "outputs/a.png", "description": "", "conversation": "x"}),
    ],
)
def test_claude_cannot_choose_the_folder_or_conversation(conversation, name, tool_input):
    with pytest.raises(TypeError, match="multiple values"):
        tools.run(name, tool_input, conversation)


# ---- Uploaded files ----------------------------------------------------------


def test_csv_upload_is_named_in_the_question(monkeypatch, conversation):
    (conversation.workspace / "uploads" / "sales.csv").write_text("a,b\n1,2\n")
    fake_claude(monkeypatch, reply("end_turn", text("ok")))

    list(agent.run_turn(conversation, "Sum column b", ["sales.csv"]))

    assert conversation.history[0]["content"] == [
        {"type": "text", "text": "Files I uploaded:\n- uploads/sales.csv\n\nSum column b"}
    ]


def test_pdf_upload_is_attached_as_a_document(monkeypatch, conversation):
    pdf = make_pdf(3)
    (conversation.workspace / "uploads" / "report.pdf").write_bytes(pdf)
    fake_claude(monkeypatch, reply("end_turn", text("ok")))

    list(agent.run_turn(conversation, "Summarize it", ["report.pdf"]))

    document, question = conversation.history[0]["content"]
    assert document == {
        "type": "document",
        "title": "report.pdf",
        "source": {
            "type": "base64",
            "media_type": "application/pdf",
            "data": base64.standard_b64encode(pdf).decode("ascii"),
        },
    }
    assert question["text"].startswith("Files I uploaded:\n- uploads/report.pdf\n")


def test_a_long_pdf_upload_is_listed_not_attached(monkeypatch, conversation):
    (conversation.workspace / "uploads" / "filing.pdf").write_bytes(make_pdf(30))
    fake_claude(monkeypatch, reply("end_turn", text("ok")))

    list(agent.run_turn(conversation, "What are the risk factors?", ["filing.pdf"]))

    [question] = conversation.history[0]["content"]  # no document block
    assert question["text"].startswith(
        "Files I uploaded:\n- uploads/filing.pdf (uploads/filing.pdf has 30 pages, too many"
    )
    assert "read_document('uploads/filing.pdf', pages='1-5')" in question["text"]


def test_missing_upload_is_an_error_and_leaves_no_history(monkeypatch, conversation):
    fake_claude(monkeypatch, reply("end_turn", text("never sent")))

    events = list(agent.run_turn(conversation, "hi", ["gone.csv"]))

    assert events == [{"type": "error", "message": "ValueError: Uploaded file not found: gone.csv"}]
    assert conversation.history == []
