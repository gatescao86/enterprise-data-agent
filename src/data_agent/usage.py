"""Usage: what each agent run used, the limits on it, and the switch that stops runs.

Tracked always (schema in db.py):
  usage_runs    one row per run: tokens, estimated cost, Snowflake time, sandbox runs
  usage_limits  the limits, changed live (Usage page, PATCH /api/admin/limits or the
                CLI below): read on every reservation, so no redeploy is needed

Enforced only in hosted mode (AUTH=on):
  reserve()     before a run, in one write transaction: refuses when the switch
                is off or a per-user, daily or lifetime limit would be passed
  RunBudget     during a run: steps, cost, output tokens, SQL and sandbox budgets
  finish()      after it: releases the reservation; a run that failed before any
                answer is given back to the user (its cost still counts)

Totals are sums over usage_runs, so they can't drift from the runs. A running
run counts at its reserved cost until it finishes. Days are UTC.

CLI:
  uv run python -m data_agent.usage show
  uv run python -m data_agent.usage set daily.cost_usd 25
  uv run python -m data_agent.usage set live_execution 0
"""

import math
import os
import sys
import time
import uuid
from contextlib import closing
from datetime import UTC, datetime

from data_agent import config
from data_agent import db as database
from data_agent.users import User

# Price per million tokens: input, output, cache read, cache write (5-minute).
MODEL_PRICES = {
    "claude-sonnet-5-5": (2.00, 10.00, 0.10, 2.50),
    "claude-opus-5-5": (4.00, 20.00, 0.20, 5.00),
}
MODEL = os.environ.get("DATA_AGENT_MODEL", "claude-opus-5-5")
# Unknown models are priced like Opus 5.5: an overestimate is the safe side.
PRICES = MODEL_PRICES.get(MODEL, MODEL_PRICES["claude-opus-5-5"])

# key: (default, what it limits). Costs in US dollars, times in seconds.
LIMITS = {
    "live_execution": (1, "1: new runs allowed; 0: every new run is refused"),
    "user.runs": (1, "runs per user, ever"),
    "user.cost_usd": (0.75, "estimated cost per user, ever"),
    "run.max_steps": (12, "tool rounds per run"),
    "run.cost_usd": (0.75, "estimated cost per run (reserved at the start)"),
    "run.max_output_tokens": (8000, "output tokens per model call"),
    "run.sql_queries": (15, "Snowflake queries per run"),
    "run.sql_seconds": (120, "Snowflake time per run"),
    "run.sandbox_runs": (10, "Python sandbox runs per run"),
    "daily.runs": (100, "runs per UTC day, all users"),
    "daily.cost_usd": (20, "estimated cost per UTC day, all users"),
    "daily.sql_seconds": (1800, "Snowflake time per UTC day, all users"),
    "daily.signups": (200, "new accounts per UTC day"),
    "lifetime.runs": (2000, "runs ever, all users"),
    "lifetime.cost_usd": (300, "estimated cost ever, all users"),
    "lifetime.sql_seconds": (36000, "Snowflake time ever, all users"),
    "price.input": (PRICES[0], "$ per million input tokens"),
    "price.output": (PRICES[1], "$ per million output tokens"),
    "price.cache_read": (PRICES[2], "$ per million cache-read tokens"),
    "price.cache_write": (PRICES[3], "$ per million cache-write tokens"),
    "price.credits_per_hour": (1, "Snowflake credits per warehouse hour (XS = 1)"),
}

# Without limits (local mode): the agent's own step cap and output size.
UNLIMITED_STEPS = 20
UNLIMITED_OUTPUT_TOKENS = 16000
WRAP_UP_OUTPUT_TOKENS = 2000
STALE_SECONDS = 30 * 60  # a run still 'running' after this was cut off (a crash)
# The hard cap on one Snowflake statement.
MAX_STATEMENT_SECONDS = 60

# The page adds where to go next (the demo projects, running it yourself).
MESSAGES = {
    "disabled": "Live questions are paused right now.",
    "user": "You've used your free question.",
    "daily": "The demo has reached today's limit. Try again tomorrow.",
    "lifetime": "The demo has reached its overall limit.",
    "snowflake": "The demo's data warehouse has reached today's limit. Try again tomorrow.",
}


class LimitReached(Exception):
    def __init__(self, reason: str):
        super().__init__(MESSAGES[reason])
        self.reason = reason


def enforced() -> bool:
    return config.hosted()


def today() -> str:
    return datetime.now(UTC).date().isoformat()


# ---- Limits ---------------------------------------------------------------------


def limits() -> dict[str, float]:
    """Every limit: the defaults with the stored changes."""
    with closing(database.connect()) as db:
        return read_limits(db)


def read_limits(db) -> dict[str, float]:
    values = {key: float(default) for key, (default, _) in LIMITS.items()}
    return values | dict(db.execute("SELECT key, value FROM usage_limits").fetchall())


def set_limit(key: str, value: float) -> None:
    """Change one limit; it applies from the next run. ValueError: unknown key
    or a negative value."""
    if key not in LIMITS:
        raise ValueError(f"No limit named {key!r}.")
    if not math.isfinite(value) or value < 0:
        raise ValueError(f"{key} must be a number of 0 or more.")
    with closing(database.connect()) as db, db:
        db.execute(
            """INSERT INTO usage_limits (key, value, updated) VALUES (?, ?, ?)
               ON CONFLICT (key) DO UPDATE
               SET value = excluded.value, updated = excluded.updated""",
            (key, value, time.time()),
        )


# ---- Totals ---------------------------------------------------------------------

# A running run counts at least its reservation.
COMMITTED_COST = "CASE WHEN status = 'running' THEN MAX(reserved_cost, cost_usd) ELSE cost_usd END"


def totals(db, where: str = "1", params: tuple = ()) -> dict:
    """Runs (refunded ones not counted), committed cost, tokens, SQL time and credits."""
    row = db.execute(
        f"""SELECT COUNT(*) - COALESCE(SUM(refunded), 0), COALESCE(SUM({COMMITTED_COST}), 0),
                   COALESCE(SUM(cost_usd), 0), COALESCE(SUM(input_tokens), 0),
                   COALESCE(SUM(cache_read_tokens), 0), COALESCE(SUM(cache_write_tokens), 0),
                   COALESCE(SUM(output_tokens), 0), COALESCE(SUM(sql_queries), 0),
                   COALESCE(SUM(sql_seconds), 0), COALESCE(SUM(est_credits), 0),
                   COALESCE(SUM(status = 'running'), 0)
            FROM usage_runs WHERE {where}""",
        params,
    ).fetchone()
    keys = (
        "runs",
        "committed_cost_usd",
        "cost_usd",
        "input_tokens",
        "cache_read_tokens",
        "cache_write_tokens",
        "output_tokens",
        "sql_queries",
        "sql_seconds",
        "est_credits",
        "running",
    )
    return dict(zip(keys, row, strict=True))


def sweep_stale(db) -> None:
    """Runs cut off by a crash stop holding their reservation."""
    db.execute(
        """UPDATE usage_runs SET status = 'abandoned', ended = ?
           WHERE status = 'running' AND started < ?""",
        (time.time(), time.time() - STALE_SECONDS),
    )


def check(db, user: User, values: dict) -> str | None:
    """The first limit a new run would pass, or None."""
    if values["live_execution"] < 1:
        return "disabled"
    if snowflake_paused(db):
        return "snowflake"
    cost = values["run.cost_usd"]
    scopes = [("daily", "day = ?", (today(),)), ("lifetime", "1", ())]
    if not user.is_owner:
        # A refunded run doesn't count against its user at all.
        scopes.insert(0, ("user", "user_id = ? AND refunded = 0", (user.id,)))
    for scope, where, params in scopes:
        used = totals(db, where, params)
        if used["runs"] + 1 > values[f"{scope}.runs"]:
            return scope
        if used["committed_cost_usd"] + cost > values[f"{scope}.cost_usd"] + 1e-9:
            return scope
        if scope != "user" and used["sql_seconds"] >= values[f"{scope}.sql_seconds"]:
            return scope
    return None


# ---- Before a run -----------------------------------------------------------------


def reserve(user: User, conversation_id: str, kind: str) -> "RunBudget":
    """Start a run's row, reserving its per-run cost. LimitReached (hosted mode):
    a limit would be passed; nothing is written.

    BEGIN IMMEDIATE takes SQLite's write lock before the checks, so two runs
    can't both pass a limit that has room for one."""
    with closing(database.connect()) as db:
        db.isolation_level = None  # manual transaction
        db.execute("BEGIN IMMEDIATE")
        try:
            values = read_limits(db)
            sweep_stale(db)
            reason = check(db, user, values) if enforced() else None
            if reason:
                db.execute("COMMIT")  # keeps the sweep
                raise LimitReached(reason)
            run_id = uuid.uuid4().hex
            db.execute(
                """INSERT INTO usage_runs (id, user_id, conversation_id, kind, status, day,
                                           reserved_cost, started)
                   VALUES (?, ?, ?, ?, 'running', ?, ?, ?)""",
                (
                    run_id,
                    user.id,
                    conversation_id,
                    kind,
                    today(),
                    values["run.cost_usd"] if enforced() else 0,
                    time.time(),
                ),
            )
            db.execute("COMMIT")
        except LimitReached:
            raise
        except BaseException:
            db.execute("ROLLBACK")
            raise
    return RunBudget(run_id, values, enforced())


def availability(user: User) -> dict:
    """Whether this user could start a run now: {"available", "reason", "message",
    "runs_left"}. runs_left: a trial user's runs left (None: no per-user limit)."""
    if not enforced():
        return {"available": True, "reason": None, "message": None, "runs_left": None}
    values = limits()
    with closing(database.connect()) as db:
        reason = check(db, user, values)
        used = totals(db, "user_id = ? AND refunded = 0", (user.id,))["runs"]
    left = None if user.is_owner else max(0, int(values["user.runs"]) - used)
    return {
        "available": reason is None,
        "reason": reason,
        "message": MESSAGES.get(reason),
        "runs_left": left,
    }


def signup_allowed() -> bool:
    """Whether another account may be made today."""
    start = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    with closing(database.connect()) as db:
        (made,) = db.execute("SELECT COUNT(*) FROM users WHERE created >= ?", (start,)).fetchone()
    return made < limits()["daily.signups"]


# ---- Snowflake's own limit ----------------------------------------------------------


def note_snowflake_suspended() -> None:
    """The warehouse's resource monitor stopped it: refuse new runs for the rest
    of the UTC day."""
    with closing(database.connect()) as db, db:
        db.execute(
            """INSERT INTO usage_flags (key, value) VALUES ('snowflake_paused', ?)
               ON CONFLICT (key) DO UPDATE SET value = excluded.value""",
            (today(),),
        )


def claim_daily(key: str) -> bool:
    """True once per UTC day for this key (e.g. a daily clean-up), across threads."""
    with closing(database.connect()) as db, db:
        changed = db.execute(
            """INSERT INTO usage_flags (key, value) VALUES (?, ?)
               ON CONFLICT (key) DO UPDATE SET value = excluded.value
               WHERE usage_flags.value != excluded.value""",
            (f"daily:{key}", today()),
        ).rowcount
    return changed == 1


def snowflake_paused(db) -> bool:
    row = db.execute("SELECT value FROM usage_flags WHERE key = 'snowflake_paused'").fetchone()
    return bool(row and row[0] == today())


# ---- During a run -------------------------------------------------------------------


class BudgetUsedUp(ValueError):
    """A per-run, daily or lifetime budget for a tool is used up. Sent to the model
    as a tool error, so it answers from what it has."""


class RunBudget:
    """One run's budgets and running totals. Each add_*() writes to its row."""

    def __init__(self, run_id: str, values: dict, enforce: bool):
        self.run_id = run_id
        self.values = values
        self.enforce = enforce
        self.cost = 0.0
        self.last_call_cost = 0.0
        self.sql_queries = 0
        self.sql_seconds = 0.0
        self.sandbox_runs = 0
        self.wrote_text = False
        self.stop_reason: str | None = None

    @property
    def max_steps(self) -> int:
        return int(self.values["run.max_steps"]) if self.enforce else UNLIMITED_STEPS

    @property
    def max_output_tokens(self) -> int:
        if not self.enforce:
            return UNLIMITED_OUTPUT_TOKENS
        return max(1, int(self.values["run.max_output_tokens"]))

    def update(self, sql: str, params: tuple) -> None:
        with closing(database.connect()) as db, db:
            db.execute(f"UPDATE usage_runs SET {sql} WHERE id = ?", (*params, self.run_id))

    # The model

    def add_llm(self, usage) -> None:
        """Add one model call's tokens and their estimated cost."""
        v = self.values
        cache_read = usage.cache_read_input_tokens or 0
        cache_write = usage.cache_creation_input_tokens or 0
        cost = (
            usage.input_tokens * v["price.input"]
            + usage.output_tokens * v["price.output"]
            + cache_read * v["price.cache_read"]
            + cache_write * v["price.cache_write"]
        ) / 1_000_000
        self.cost += cost
        self.last_call_cost = cost
        self.update(
            """input_tokens = input_tokens + ?, output_tokens = output_tokens + ?,
               cache_read_tokens = cache_read_tokens + ?,
               cache_write_tokens = cache_write_tokens + ?,
               llm_calls = llm_calls + 1, cost_usd = cost_usd + ?""",
            (usage.input_tokens, usage.output_tokens, cache_read, cache_write, cost),
        )

    def out_of_money(self) -> bool:
        """Whether another call like the last one would pass the run's cost budget."""
        if not self.enforce:
            return False
        if self.cost + self.last_call_cost > self.values["run.cost_usd"]:
            self.stop_reason = "cost"
            return True
        return False

    # Snowflake

    def check_sql(self) -> None:
        """BudgetUsedUp: no Snowflake time or queries left for this run, today or ever."""
        if not self.enforce:
            return
        v = self.values
        if self.sql_queries >= v["run.sql_queries"] or self.sql_seconds >= v["run.sql_seconds"]:
            self.stop_reason = "sql"
            raise BudgetUsedUp(
                "The query budget for this question is used up. Don't query again: "
                "answer from the results you have."
            )
        with closing(database.connect()) as db:
            day = totals(db, "day = ?", (today(),))["sql_seconds"]
            ever = totals(db)["sql_seconds"]
        if day >= v["daily.sql_seconds"] or ever >= v["lifetime.sql_seconds"]:
            self.stop_reason = "sql"
            raise BudgetUsedUp(
                "The demo's query budget is used up. Don't query again: answer from the "
                "results you have, and say the data warehouse limit was reached."
            )

    def statement_timeout(self) -> int:
        """Seconds one statement may run: the cap, or this run's time left."""
        if not self.enforce:
            return MAX_STATEMENT_SECONDS
        left = self.values["run.sql_seconds"] - self.sql_seconds
        return max(1, min(MAX_STATEMENT_SECONDS, math.ceil(left)))

    def add_sql(self, seconds: float) -> None:
        credits = seconds * self.values["price.credits_per_hour"] / 3600
        self.sql_queries += 1
        self.sql_seconds += seconds
        self.update(
            """sql_queries = sql_queries + 1, sql_seconds = sql_seconds + ?,
               est_credits = est_credits + ?""",
            (seconds, credits),
        )

    # The sandbox

    def check_sandbox(self) -> None:
        if self.enforce and self.sandbox_runs >= self.values["run.sandbox_runs"]:
            self.stop_reason = "sandbox"
            raise BudgetUsedUp(
                "The Python budget for this question is used up. Don't run code again: "
                "answer from what you have."
            )

    def add_sandbox(self) -> None:
        self.sandbox_runs += 1
        self.update("sandbox_runs = sandbox_runs + 1", ())


# ---- After a run ----------------------------------------------------------------------


def finish(budget: RunBudget, ok: bool) -> None:
    """Close the run's row. A failed run that wrote no answer is refunded: it
    doesn't count toward the user's runs (its cost still counts)."""
    refunded = int(not ok and not budget.wrote_text)
    budget.update(
        "status = ?, ended = ?, stop_reason = COALESCE(stop_reason, ?), refunded = ?",
        ("done" if ok else "failed", time.time(), budget.stop_reason, refunded),
    )


# ---- Reports ----------------------------------------------------------------------------


def report(recent: int = 50) -> dict:
    """For the Usage page: totals today and ever, the limits, and the latest runs."""
    values = limits()
    with closing(database.connect()) as db:
        day = totals(db, "day = ?", (today(),))
        ever = totals(db)
        rows = db.execute(
            """SELECT r.id, r.user_id, COALESCE(u.email, r.user_id), r.kind, r.status,
                      r.started, r.ended, r.cost_usd, r.input_tokens + r.cache_read_tokens
                      + r.cache_write_tokens, r.output_tokens, r.sql_queries, r.sql_seconds,
                      r.sandbox_runs, r.stop_reason, r.refunded
               FROM usage_runs r LEFT JOIN users u ON u.id = r.user_id
               ORDER BY r.started DESC LIMIT ?""",
            (recent,),
        ).fetchall()
        signups = db.execute(
            "SELECT COUNT(*) FROM users WHERE created >= ?",
            (datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0).timestamp(),),
        ).fetchone()[0]
        paused = snowflake_paused(db)
    keys = (
        "id",
        "user_id",
        "user",
        "kind",
        "status",
        "started",
        "ended",
        "cost_usd",
        "input_tokens",
        "output_tokens",
        "sql_queries",
        "sql_seconds",
        "sandbox_runs",
        "stop_reason",
        "refunded",
    )
    return {
        "enforced": enforced(),
        "model": MODEL,
        "today": {**day, "signups": signups},
        "lifetime": ever,
        "snowflake_paused": paused,
        "limits": [
            {"key": key, "value": values[key], "default": default, "description": text}
            for key, (default, text) in LIMITS.items()
        ],
        "runs": [dict(zip(keys, row, strict=True)) for row in rows],
    }


def main(args: list[str]) -> None:
    if args[:1] == ["set"] and len(args) == 3:
        set_limit(args[1], float(args[2]))
        print(f"{args[1]} = {float(args[2])}")
    elif args[:1] == ["show"]:
        data = report(recent=0)
        for item in data["limits"]:
            print(f"{item['key']:24} {item['value']:>10g}   {item['description']}")
        for period in ("today", "lifetime"):
            t = data[period]
            print(
                f"{period}: {t['runs']} runs, ${t['cost_usd']:.2f}, "
                f"{t['sql_seconds']:.0f} s SQL, {t['est_credits']:.3f} credits"
            )
    else:
        print(__doc__.split("CLI:")[1].strip())
        sys.exit(1)


if __name__ == "__main__":
    main(sys.argv[1:])
