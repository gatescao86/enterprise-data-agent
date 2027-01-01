"""Tests for citations: parsing, refs on tool results, and the Sources fix-up."""

from test_agent import ask, fake_claude, reply, text, tool_use

from data_agent import citations, semantic, tools

CITED = (
    "Deposits grew 4.1% [1] to $2.3T [2].\n\n"
    "**Sources**\n"
    "1. FDIC, Summary of Deposits, June 2025. `FDIC_SUMMARY_OF_DEPOSITS_TIMESERIES` [query](#Q1)\n"
    "2. FDIC, Summary of Deposits, June 2025. `FDIC_SUMMARY_OF_DEPOSITS_TIMESERIES` [query](#Q1)\n"
)


def test_markers_and_entries():
    assert citations.markers(CITED) == {1, 2}
    assert citations.entries(CITED) == {1, 2}
    assert citations.problems(CITED) == []


def test_markers_skip_code_links_and_the_sources_list():
    body = "See `arr[1]` and [1](https://x.org) but 5% [3].\n\n## Sources\n3. FDIC [2]\n"
    assert citations.markers(body) == {3}
    assert citations.entries(body) == {3}


def test_problems_found():
    assert citations.problems("Up 4% [1].") == ["there is no Sources list"]
    assert citations.problems("Up 4% [1], 5% [2].\n\n**Sources**\n1. FDIC\n") == [
        "no entry for [2]"
    ]


def test_unknown_refs_are_removed():
    text_ = "1. FDIC `T` [query](#Q1) [code](#Q9)"
    assert citations.drop_unknown_refs(text_, {"Q1"}) == "1. FDIC `T` [query](#Q1) "


def test_refs_are_numbered_across_turns(monkeypatch, conversation):
    monkeypatch.setattr(tools, "run", lambda name, tool_input, conversation: "rows")
    fake_claude(
        monkeypatch,
        reply(
            "tool_use",
            tool_use("t1", "run_sql", {"sql": "SELECT 1"}),
            tool_use("t2", "plan_steps", {}),
        ),
        reply("end_turn", text(CITED)),
        reply("tool_use", tool_use("t3", "run_sql", {"sql": "SELECT 2"})),
        reply("end_turn", text(CITED.replace("#Q1", "#Q3"))),
    )
    first = ask(conversation, "deposits?")
    second = ask(conversation, "and again?")

    ends = [e for e in first + second if e["type"] == "tool_end"]
    assert [e.get("ref") for e in ends] == ["Q1", None, "Q3"]
    assert ends[0]["output"] == "rows"  # the display text has no ref
    results = conversation.history[2]["content"]
    assert results[0]["content"] == "Ref Q1.\nrows"
    assert results[1]["content"] == "rows"
    assert citations.refs_in(conversation.history) == {"Q1", "Q3"}


def test_missing_sources_get_one_fix_up(monkeypatch, conversation):
    monkeypatch.setattr(tools, "run", lambda name, tool_input, conversation: "rows")
    calls = fake_claude(
        monkeypatch,
        reply("tool_use", tool_use("t1", "run_sql", {"sql": "SELECT 1"})),
        reply("end_turn", text("Deposits grew 4.1% [1].")),
        reply("end_turn", text("**Sources**\n1. FDIC, Summary of Deposits. `T` [query](#Q1)")),
    )
    events = ask(conversation, "deposits?")

    answer = events[-1]
    assert answer["type"] == "answer"
    assert (
        answer["text"]
        == "Deposits grew 4.1% [1].\n\n**Sources**\n1. FDIC, Summary of Deposits. `T` [query](#Q1)"
    )
    assert {"type": "text_delta", "text": "\n\n"} in events
    assert calls[-1]["tool_choice"] == {"type": "none"}
    assert "no Sources list" in calls[-1]["last"]["content"][0]["text"]
    # The fix-up request isn't kept; the answer in history is the combined text.
    assert [m["role"] for m in conversation.history] == ["user", "assistant", "user", "assistant"]
    assert conversation.history[-1]["content"] == [{"type": "text", "text": answer["text"]}]


def test_no_fix_up_when_cited_or_no_data_tool(monkeypatch, conversation):
    monkeypatch.setattr(tools, "run", lambda name, tool_input, conversation: "rows")
    calls = fake_claude(
        monkeypatch,
        reply("tool_use", tool_use("t1", "run_sql", {"sql": "SELECT 1"})),
        reply("end_turn", text(CITED)),
        reply("end_turn", text("Hi! Ask me about banks.")),
    )
    assert ask(conversation, "deposits?")[-1]["text"] == CITED
    assert ask(conversation, "hi")[-1]["text"] == "Hi! Ask me about banks."
    assert len(calls) == 3


def test_invented_ref_is_dropped_without_a_call(monkeypatch, conversation):
    monkeypatch.setattr(tools, "run", lambda name, tool_input, conversation: "rows")
    calls = fake_claude(
        monkeypatch,
        reply("tool_use", tool_use("t1", "run_sql", {"sql": "SELECT 1"})),
        reply("end_turn", text(CITED.replace("(#Q1)\n2.", "(#Q7)\n2."))),
    )
    answer = ask(conversation, "deposits?")[-1]["text"]
    assert "#Q7" not in answer and "#Q1" in answer
    assert len(calls) == 2
    assert conversation.history[-1]["content"][-1]["text"] == answer


def test_no_fix_up_when_the_budget_is_spent(monkeypatch, conversation):
    monkeypatch.setattr(tools, "run", lambda name, tool_input, conversation: "rows")
    replies = [
        reply("tool_use", tool_use("t1", "run_sql", {"sql": "SELECT 1"})),
        reply("end_turn", text("Up 4% [1].")),
    ]
    for r in replies:
        r.usage = None
    calls = fake_claude(monkeypatch, *replies)

    class Spent:
        max_steps, max_output_tokens, stop_reason, enforce = 5, 1000, None, True

        def out_of_money(self):
            return self.spent

        def add_llm(self, usage):
            self.spent = True

        spent = False

    conversation.budget = Spent()
    events = ask(conversation, "deposits?")
    assert events[-1].get("text") == "Up 4% [1].", events[-1]
    assert len(calls) == 2


def test_every_entity_has_exactly_one_source():
    for name, model in semantic.load_models().items():
        entities = [e["name"] for e in model.get("entities", [])]
        sources = model.get("sources")
        assert sources, f"{name} has no sources"
        assert all(s.get("name") for s in sources), name
        if len(sources) == 1 and not sources[0].get("entities"):
            continue
        covered = [e for s in sources for e in s.get("entities", [])]
        assert sorted(covered) == sorted(entities), name


def test_an_answer_without_markers_is_rewritten_quietly(monkeypatch, conversation):
    monkeypatch.setattr(tools, "run", lambda name, tool_input, conversation: "rows")
    calls = fake_claude(
        monkeypatch,
        reply("tool_use", tool_use("t1", "run_sql", {"sql": "SELECT 1"})),
        reply("end_turn", text("- Deposits grew 4.1%.")),
        reply("end_turn", text(CITED)),
    )
    events = ask(conversation, "deposits?")

    assert events[-1] == {"type": "answer", "text": CITED.strip()}
    assert not any(e["type"] == "text_delta" for e in events)  # the rewrite isn't streamed
    assert "no [n] citation markers" in calls[-1]["last"]["content"][0]["text"]
    assert conversation.history[-1]["content"] == [{"type": "text", "text": CITED.strip()}]


def test_a_rewrite_without_markers_keeps_the_original(monkeypatch, conversation):
    monkeypatch.setattr(tools, "run", lambda name, tool_input, conversation: "rows")
    fake_claude(
        monkeypatch,
        reply("tool_use", tool_use("t1", "run_sql", {"sql": "SELECT 1"})),
        reply("end_turn", text("Deposits grew 4.1%.")),
        reply("end_turn", text("Still 4.1%, no markers.")),
    )
    assert ask(conversation, "deposits?")[-1]["text"] == "Deposits grew 4.1%."


def test_needs_markers():
    assert citations.needs_markers("Deposits grew 4.1%.")
    assert not citations.needs_markers("I couldn't find that table.")
    assert not citations.needs_markers(CITED)


def test_workflow_answers_must_cite():
    from data_agent import industries

    assert "[n] citation marker" in industries.WORKFLOW_RULES
    assert "sources:" not in industries.WORKFLOW_RULES
