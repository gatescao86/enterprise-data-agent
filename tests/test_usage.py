"""Usage tracking, limits, reservations and per-run budgets (usage.py)."""

import threading
from contextlib import closing
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from data_agent import agent, auth, llm, server, tools, usage, users, workspace
from data_agent import db as database
from data_agent.conversations import Conversation


@pytest.fixture
def hosted(tmp_path, monkeypatch):
    """Hosted mode on a fresh database."""
    monkeypatch.setattr(workspace, "ROOT", tmp_path)
    monkeypatch.setenv("AUTH", "on")
    monkeypatch.setenv("OWNER_EMAILS", "owner@example.com")


def trial(n: int = 1) -> users.User:
    return users.sign_in("github", f"t{n}", f"t{n}@example.com", f"Trial {n}")


def owner() -> users.User:
    return users.sign_in("google", "o1", "owner@example.com", "Owner")


def tokens(input=1000, output=100, cache_read=0, cache_write=0):
    return SimpleNamespace(
        input_tokens=input,
        output_tokens=output,
        cache_read_input_tokens=cache_read,
        cache_creation_input_tokens=cache_write,
    )


def row(run_id: str) -> dict:
    with closing(database.connect()) as db:
        db.row_factory = __import__("sqlite3").Row
        return dict(db.execute("SELECT * FROM usage_runs WHERE id = ?", (run_id,)).fetchone())


# ---- Reservations ----------------------------------------------------------------


def test_a_trial_user_gets_one_run(hosted):
    user = trial()
    budget = usage.reserve(user, "c1", "message")
    usage.finish(budget, ok=True)
    with pytest.raises(usage.LimitReached) as refused:
        usage.reserve(user, "c2", "message")
    assert refused.value.reason == "user"
    assert usage.availability(user)["reason"] == "user"
    assert usage.reserve(trial(2), "c3", "message")  # another user still can


def test_owners_have_no_per_user_limit(hosted):
    me = owner()
    for n in range(3):
        usage.finish(usage.reserve(me, f"c{n}", "message"), ok=True)


def test_the_switch_stops_every_new_run(hosted):
    usage.set_limit("live_execution", 0)
    for user in (trial(), owner()):
        with pytest.raises(usage.LimitReached, match="paused") as refused:
            usage.reserve(user, "c", "message")
        assert refused.value.reason == "disabled"
    usage.set_limit("live_execution", 1)
    assert usage.reserve(trial(), "c", "message")


def test_daily_and_lifetime_limits(hosted):
    usage.set_limit("daily.runs", 2)
    me = owner()
    usage.reserve(me, "a", "message")
    usage.reserve(me, "b", "message")
    with pytest.raises(usage.LimitReached) as refused:
        usage.reserve(me, "c", "message")
    assert refused.value.reason == "daily"
    usage.set_limit("daily.runs", 100)
    usage.set_limit("lifetime.cost_usd", 2.0)  # two reserved runs hold $1.50
    with pytest.raises(usage.LimitReached) as refused:
        usage.reserve(me, "d", "message")
    assert refused.value.reason == "lifetime"


def test_running_runs_count_at_their_reserved_cost(hosted):
    usage.set_limit("daily.cost_usd", 1.0)  # room for one $0.75 reservation
    me = owner()
    budget = usage.reserve(me, "a", "message")
    with pytest.raises(usage.LimitReached):
        usage.reserve(me, "b", "message")
    budget.add_llm(tokens(input=10_000, output=1_000))  # $0.03 at Opus prices
    usage.finish(budget, ok=True)
    assert usage.reserve(me, "b", "message")  # now only the actual cost counts


def test_concurrent_reservations_never_pass_a_limit(hosted):
    usage.set_limit("daily.runs", 5)
    me = owner()
    won = []

    def try_once(n: int) -> None:
        try:
            usage.reserve(me, f"c{n}", "message")
            won.append(n)
        except usage.LimitReached:
            pass

    threads = [threading.Thread(target=try_once, args=(n,)) for n in range(20)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(won) == 5


def test_a_changed_limit_applies_to_the_next_reservation(hosted):
    user = trial()
    usage.finish(usage.reserve(user, "c1", "message"), ok=True)
    usage.set_limit("user.runs", 2)
    assert usage.reserve(user, "c2", "message")


def test_limits_reject_unknown_keys_and_negative_values(hosted):
    with pytest.raises(ValueError, match="No limit"):
        usage.set_limit("daily.nope", 1)
    with pytest.raises(ValueError, match="0 or more"):
        usage.set_limit("daily.runs", -1)


def test_stale_runs_are_swept(hosted, monkeypatch):
    usage.set_limit("daily.cost_usd", 1.0)
    me = owner()
    stuck = usage.reserve(me, "a", "message")
    monkeypatch.setattr(usage, "STALE_SECONDS", -1)
    assert usage.reserve(me, "b", "message")  # the stuck run no longer holds $0.75
    assert row(stuck.run_id)["status"] == "abandoned"


def test_a_run_that_failed_before_answering_is_refunded(hosted):
    user = trial()
    budget = usage.reserve(user, "c1", "message")
    budget.add_llm(tokens())
    usage.finish(budget, ok=False)
    assert row(budget.run_id)["refunded"] == 1
    assert usage.reserve(user, "c2", "message")  # the run was given back
    with closing(database.connect()) as db:
        assert usage.totals(db)["cost_usd"] > 0  # its cost still counts


def test_a_failed_run_that_answered_is_not_refunded(hosted):
    user = trial()
    budget = usage.reserve(user, "c1", "message")
    budget.wrote_text = True
    usage.finish(budget, ok=False)
    with pytest.raises(usage.LimitReached):
        usage.reserve(user, "c2", "message")


def test_without_hosted_mode_runs_are_recorded_but_not_limited(tmp_path, monkeypatch):
    monkeypatch.setattr(workspace, "ROOT", tmp_path)
    monkeypatch.delenv("AUTH", raising=False)
    usage.set_limit("live_execution", 0)
    budget = usage.reserve(users.LOCAL, "c", "message")
    assert budget.max_steps == usage.UNLIMITED_STEPS
    assert row(budget.run_id)["reserved_cost"] == 0
    assert usage.availability(users.LOCAL)["available"]


def test_signups_per_day(hosted):
    usage.set_limit("daily.signups", 1)
    assert usage.signup_allowed()
    trial()
    assert not usage.signup_allowed()


def test_snowflake_stopping_pauses_new_runs_for_the_day(hosted):
    usage.note_snowflake_suspended()
    with pytest.raises(usage.LimitReached) as refused:
        usage.reserve(owner(), "c", "message")
    assert refused.value.reason == "snowflake"


# ---- Tracking ------------------------------------------------------------------------


def test_tokens_cost_and_sql_add_up(hosted):
    usage.set_limit("price.input", 2)
    usage.set_limit("price.output", 10)
    usage.set_limit("price.cache_read", 0.1)
    usage.set_limit("price.cache_write", 2.5)
    budget = usage.reserve(owner(), "c", "message")
    budget.add_llm(tokens(input=1_000_000, output=100_000, cache_read=1_000_000))
    budget.add_llm(tokens(input=0, output=0, cache_write=1_000_000))
    budget.add_sql(36.0)
    saved = row(budget.run_id)
    assert saved["cost_usd"] == pytest.approx(2 + 1 + 0.1 + 2.5)
    assert saved["llm_calls"] == 2
    assert saved["sql_queries"] == 1
    assert saved["est_credits"] == pytest.approx(0.01)  # 36 s of a 1-credit-per-hour warehouse
    report = usage.report()
    assert report["today"]["cost_usd"] == pytest.approx(5.6)
    assert report["runs"][0]["id"] == budget.run_id


# ---- Per-run budgets ----------------------------------------------------------------


def test_sql_and_sandbox_budgets_refuse_with_a_tool_error(hosted, work, monkeypatch):
    usage.set_limit("run.sql_queries", 1)
    usage.set_limit("run.sandbox_runs", 0)
    conversation = Conversation(id="c", workspace=work)
    conversation.budget = usage.reserve(owner(), "c", "message")
    monkeypatch.setattr(tools, "run_sql", lambda **kwargs: "ok")
    monkeypatch.setitem(tools.FUNCTIONS, "run_sql", tools.run_sql)
    assert tools.run("run_sql", {"sql": "SELECT 1"}, conversation) == "ok"
    with pytest.raises(usage.BudgetUsedUp, match="query budget"):
        tools.run("run_sql", {"sql": "SELECT 1"}, conversation)
    with pytest.raises(usage.BudgetUsedUp, match="Python budget"):
        tools.run("run_python", {"code": "print(1)"}, conversation)
    assert conversation.budget.stop_reason == "sandbox"


def test_daily_sql_time_refuses_queries_mid_run(hosted, work, monkeypatch):
    usage.set_limit("daily.sql_seconds", 10)
    conversation = Conversation(id="c", workspace=work)
    conversation.budget = usage.reserve(owner(), "c", "message")
    conversation.budget.add_sql(10)
    with pytest.raises(usage.BudgetUsedUp, match="demo's query budget"):
        tools.run("run_sql", {"sql": "SELECT 1"}, conversation)


def test_the_statement_timeout_is_the_run_time_left(hosted):
    usage.set_limit("run.sql_seconds", 100)
    budget = usage.reserve(owner(), "c", "message")
    assert budget.statement_timeout() == 60
    budget.add_sql(70.5)
    assert budget.statement_timeout() == 30


def fake_llm(monkeypatch, calls: list, cost_tokens: int):
    """Claude asks for one tool each call until tools are disabled, then answers."""

    def stream(messages, system, tools, tool_choice=None, max_tokens=16000):
        calls.append({"tool_choice": tool_choice, "max_tokens": max_tokens})
        if False:
            yield
        usage_ = tokens(input=cost_tokens, output=0)
        if tool_choice == {"type": "none"}:
            text = SimpleNamespace(type="text", text="Done.", model_dump=lambda **k: {})
            return SimpleNamespace(stop_reason="end_turn", content=[text], usage=usage_)
        call = SimpleNamespace(
            type="tool_use",
            id=f"t{len(calls)}",
            name="read_guide",
            input={"name": "x"},
            model_dump=lambda **k: {"type": "tool_use"},
        )
        return SimpleNamespace(stop_reason="tool_use", content=[call], usage=usage_)

    monkeypatch.setattr(llm, "stream", stream)
    monkeypatch.setattr(tools, "run", lambda name, tool_input, conversation: "guide text")


def test_the_cost_budget_stops_the_loop_with_a_wrap_up(hosted, work, monkeypatch):
    usage.set_limit("run.cost_usd", 0.5)
    usage.set_limit("price.input", 1)  # 200k tokens = $0.20 a call
    calls: list = []
    fake_llm(monkeypatch, calls, cost_tokens=200_000)
    conversation = Conversation(id="c", workspace=work)
    conversation.budget = usage.reserve(owner(), "c", "message")
    events = list(agent.run_turn(conversation, "question"))
    assert events[-1] == {"type": "answer", "text": "Done."}
    # $0.20, $0.40, then another $0.20 would pass $0.50: wrap up.
    assert len(calls) == 3
    assert calls[-1] == {"tool_choice": {"type": "none"}, "max_tokens": 2000}
    assert conversation.budget.stop_reason == "cost"
    assert calls[0]["max_tokens"] == 8000


def test_the_step_budget_comes_from_the_limits(hosted, work, monkeypatch):
    usage.set_limit("run.max_steps", 2)
    calls: list = []
    fake_llm(monkeypatch, calls, cost_tokens=10)
    conversation = Conversation(id="c", workspace=work)
    conversation.budget = usage.reserve(owner(), "c", "message")
    list(agent.run_turn(conversation, "question"))
    assert len(calls) == 3  # two steps, then the wrap-up
    assert conversation.budget.stop_reason == "steps"


# ---- The API ----------------------------------------------------------------------


def signed_in(client: TestClient, user: users.User) -> TestClient:
    client.cookies.set(auth.SESSION_COOKIE, users.new_session(user.id))
    client.headers["X-Requested-With"] = "fetch"
    return client


@pytest.fixture
def client(hosted, monkeypatch):
    monkeypatch.setattr(server, "CONVERSATIONS", {})

    def run_turn(conversation, text, files, document=None):
        yield {"type": "answer", "text": "An answer."}

    monkeypatch.setattr(agent, "run_turn", run_turn)
    return TestClient(server.app)


def test_the_second_question_is_refused_but_the_chat_stays_readable(client):
    signed_in(client, trial())
    chat = client.post("/api/conversations", json={"industry": "banking"}).json()["id"]
    first = client.post(f"/api/conversations/{chat}/messages", json={"text": "hi"})
    assert "An answer." in first.text
    second = client.post(f"/api/conversations/{chat}/messages", json={"text": "again"})
    assert second.status_code == 429
    assert second.json()["detail"]["reason"] == "user"
    assert client.get(f"/api/conversations/{chat}").status_code == 200
    assert client.get("/api/me").json()["live"] == {
        "available": False,
        "reason": "user",
        "message": usage.MESSAGES["user"],
        "runs_left": 0,
    }


def test_usage_routes_are_for_owners(client):
    signed_in(client, trial())
    assert client.get("/api/admin/usage").status_code == 403
    assert client.patch("/api/admin/limits", json={"values": {"daily.runs": 5}}).status_code == 403
    signed_in(client, owner())
    assert client.get("/api/admin/usage").json()["enforced"] is True
    changed = client.patch("/api/admin/limits", json={"values": {"live_execution": 0}})
    assert next(i for i in changed.json()["limits"] if i["key"] == "live_execution")["value"] == 0
    assert client.patch("/api/admin/limits", json={"values": {"nope": 1}}).status_code == 422
