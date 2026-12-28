"""Schedules: run a workflow again on its own, daily, weekly, monthly or quarterly.

A schedule belongs to a workflow's project. Each run is a new chat in that
project, made by the server exactly like a rerun (server.run_scheduled).

Times are kept in the user's own time zone (an IANA name such as
"America/New_York", from the browser), because a server in the cloud usually
runs in UTC. `next_run` is stored as seconds since 1970 (UTC), so finding the
due schedules is a plain comparison.

Built to run on more than one server at once: a run starts only after
claim() wins an atomic UPDATE, so two instances (or a timer and a cron call)
never run the same schedule twice.
"""

import calendar
import json
import re
import time
import uuid
from contextlib import closing
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from datetime import time as clock
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from data_agent import db as database

FREQUENCIES = ("daily", "weekly", "monthly", "quarterly")
WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
QUARTER_MONTHS = (1, 4, 7, 10)
# A run still 'running' after this long died with its server: it counts as failed.
STUCK_AFTER = 2 * 60 * 60

COLUMNS = (
    "id, project_id, industry, workflow_id, inputs, frequency, weekday, day, time, timezone, "
    "enabled, next_run, last_run, last_status, last_conversation, created"
)


@dataclass
class Schedule:
    id: str
    project_id: str
    industry: str
    workflow_id: str
    inputs: dict
    frequency: str
    weekday: int | None  # 0 = Monday; weekly only
    day: int | None  # 1-31; monthly and quarterly only (a shorter month: its last day)
    time: str  # "HH:MM" in `timezone`
    timezone: str
    enabled: bool = True
    next_run: float = 0.0
    last_run: float | None = None
    last_status: str | None = None  # 'running', 'ok' or 'failed'
    last_conversation: str | None = None
    created: float = field(default_factory=time.time)

    @property
    def repeat(self) -> dict:
        return {
            "frequency": self.frequency,
            "weekday": self.weekday,
            "day": self.day,
            "time": self.time,
            "timezone": self.timezone,
        }


def from_row(row) -> Schedule:
    values = list(row)
    values[4] = json.loads(values[4])  # inputs
    values[10] = bool(values[10])  # enabled
    return Schedule(*values)


# ---- When ----------------------------------------------------------------------


def check(
    frequency: str,
    time: str,
    timezone: str,
    weekday: int | None = None,
    day: int | None = None,
) -> dict:
    """A valid repeat setting, or ValueError saying what is wrong.

    Fields a frequency doesn't use are dropped; a missing weekday means Monday,
    a missing day the 1st."""
    if frequency not in FREQUENCIES:
        raise ValueError(f"frequency must be one of {', '.join(FREQUENCIES)}")
    match = re.fullmatch(r"(\d{1,2}):(\d{2})", time or "")
    if not match or int(match[1]) > 23 or int(match[2]) > 59:
        raise ValueError("time must be HH:MM, 24-hour (e.g. 09:00)")
    try:
        ZoneInfo(timezone)
    except (ZoneInfoNotFoundError, ValueError):
        raise ValueError(f"Unknown time zone {timezone!r} (e.g. America/New_York)") from None
    repeat = {
        "frequency": frequency,
        "time": f"{int(match[1]):02d}:{match[2]}",
        "timezone": timezone,
        "weekday": None,
        "day": None,
    }
    if frequency == "weekly":
        weekday = 0 if weekday is None else weekday
        if not isinstance(weekday, int) or not 0 <= weekday <= 6:
            raise ValueError("weekday must be 0 (Monday) to 6 (Sunday)")
        repeat["weekday"] = weekday
    if frequency in ("monthly", "quarterly"):
        day = 1 if day is None else day
        if not isinstance(day, int) or not 1 <= day <= 31:
            raise ValueError("day must be 1 to 31")
        repeat["day"] = day
    return repeat


def change(current: dict, **changes) -> dict | None:
    """`current` with the given fields changed (None = unchanged), checked; or
    None if nothing is changed. A new frequency keeps only the weekday or day
    given with it (each frequency uses its own)."""
    changes = {key: value for key, value in changes.items() if value is not None}
    if not changes:
        return None
    merged = {**current, **changes}
    if "frequency" in changes:
        merged["weekday"], merged["day"] = changes.get("weekday"), changes.get("day")
    return check(**merged)


def next_run(repeat: dict, after: float) -> float:
    """The first run time strictly after `after`, as seconds since 1970.

    Worked out on the calendar of the schedule's time zone, so 9:00 stays 9:00
    across daylight-saving changes."""
    zone = ZoneInfo(repeat["timezone"])
    now = datetime.fromtimestamp(after, zone)
    hour, minute = (int(part) for part in repeat["time"].split(":"))

    def at(day: date) -> datetime:
        return datetime.combine(day, clock(hour, minute), tzinfo=zone)

    frequency = repeat["frequency"]
    if frequency in ("daily", "weekly"):
        step = 1 if frequency == "daily" else 7
        ahead = 0 if frequency == "daily" else (repeat["weekday"] - now.weekday()) % 7
        candidate = at(now.date() + timedelta(days=ahead))
        if candidate <= now:
            candidate = at(now.date() + timedelta(days=ahead + step))
        return candidate.timestamp()

    # Monthly or quarterly: the first fitting month, from this one on. A day
    # the month doesn't have (the 31st in April) is its last day.
    for months in range(13):
        year, month = divmod(now.month - 1 + months, 12)
        year, month = now.year + year, month + 1
        if frequency == "quarterly" and month not in QUARTER_MONTHS:
            continue
        last = calendar.monthrange(year, month)[1]
        candidate = at(date(year, month, min(repeat["day"], last)))
        if candidate > now:
            return candidate.timestamp()
    raise AssertionError("unreachable: some month within a year always fits")


def describe(repeat: dict) -> str:
    """'Weekly on Monday at 9:00', for people (and the agent)."""
    hour, minute = repeat["time"].split(":")
    at = f"at {int(hour)}:{minute}"
    match repeat["frequency"]:
        case "daily":
            return f"Daily {at}"
        case "weekly":
            return f"Weekly on {WEEKDAYS[repeat['weekday']]} {at}"
        case "monthly":
            return f"Monthly on day {repeat['day']} {at}"
        case _:
            return f"Quarterly (Jan, Apr, Jul, Oct) on day {repeat['day']} {at}"


# ---- Storage -------------------------------------------------------------------


def create(
    project_id: str, industry: str, workflow_id: str, inputs: dict, repeat: dict
) -> Schedule:
    """A new, enabled schedule. `repeat` must come from check()."""
    schedule = Schedule(
        id=uuid.uuid4().hex,
        project_id=project_id,
        industry=industry,
        workflow_id=workflow_id,
        inputs=inputs,
        **repeat,
    )
    schedule.next_run = next_run(repeat, time.time())
    with closing(database.connect()) as db, db:
        db.execute(
            f"INSERT INTO schedules ({COLUMNS}) VALUES ({', '.join('?' * 16)})",
            (
                schedule.id,
                schedule.project_id,
                schedule.industry,
                schedule.workflow_id,
                json.dumps(schedule.inputs),
                schedule.frequency,
                schedule.weekday,
                schedule.day,
                schedule.time,
                schedule.timezone,
                int(schedule.enabled),
                schedule.next_run,
                None,
                None,
                None,
                schedule.created,
            ),
        )
    return schedule


def get(schedule_id: str) -> Schedule | None:
    with closing(database.connect()) as db:
        row = db.execute(f"SELECT {COLUMNS} FROM schedules WHERE id = ?", (schedule_id,)).fetchone()
    return from_row(row) if row else None


def list_all() -> list[Schedule]:
    """Every schedule, the next to run first (paused ones last)."""
    with closing(database.connect()) as db:
        rows = db.execute(
            f"SELECT {COLUMNS} FROM schedules ORDER BY enabled DESC, next_run"
        ).fetchall()
    return [from_row(row) for row in rows]


def find_for(project_id: str, workflow_id: str) -> Schedule | None:
    """The project's schedule of this workflow, if it has one."""
    with closing(database.connect()) as db:
        row = db.execute(
            f"SELECT {COLUMNS} FROM schedules WHERE project_id = ? AND workflow_id = ?",
            (project_id, workflow_id),
        ).fetchone()
    return from_row(row) if row else None


def update(
    schedule_id: str,
    repeat: dict | None = None,
    inputs: dict | None = None,
    enabled: bool | None = None,
) -> Schedule | None:
    """Change the repeat setting (from check()), the inputs, or pause/resume.

    A new repeat setting, or resuming, counts from now: a paused schedule
    doesn't catch up on the runs it skipped."""
    schedule = get(schedule_id)
    if schedule is None:
        return None
    if repeat is not None:
        for key, value in repeat.items():
            setattr(schedule, key, value)
    if inputs is not None:
        schedule.inputs = inputs
    if repeat is not None or (enabled and not schedule.enabled):
        schedule.next_run = next_run(schedule.repeat, time.time())
    if enabled is not None:
        schedule.enabled = enabled
    with closing(database.connect()) as db, db:
        db.execute(
            """UPDATE schedules SET frequency = ?, weekday = ?, day = ?, time = ?,
                   timezone = ?, inputs = ?, enabled = ?, next_run = ?
               WHERE id = ?""",
            (
                schedule.frequency,
                schedule.weekday,
                schedule.day,
                schedule.time,
                schedule.timezone,
                json.dumps(schedule.inputs),
                int(schedule.enabled),
                schedule.next_run,
                schedule.id,
            ),
        )
    return schedule


def delete(schedule_id: str) -> bool:
    with closing(database.connect()) as db, db:
        return db.execute("DELETE FROM schedules WHERE id = ?", (schedule_id,)).rowcount > 0


def run_soon(schedule_id: str) -> bool:
    """Make the schedule due now (Run now): the next tick runs it."""
    with closing(database.connect()) as db, db:
        changed = db.execute(
            "UPDATE schedules SET next_run = ? WHERE id = ?", (time.time(), schedule_id)
        ).rowcount
    return changed > 0


# ---- Running -------------------------------------------------------------------


def due(now: float) -> list[Schedule]:
    """Enabled schedules whose time has come and that aren't already running."""
    with closing(database.connect()) as db:
        rows = db.execute(
            f"""SELECT {COLUMNS} FROM schedules
                WHERE enabled = 1 AND next_run <= ?
                  AND (last_status IS NULL OR last_status != 'running')
                ORDER BY next_run""",
            (now,),
        ).fetchall()
    return [from_row(row) for row in rows]


def claim(schedule: Schedule, now: float) -> bool:
    """Take a due schedule for running. True for exactly one caller.

    One UPDATE checks it is still due and marks it running, and moves
    next_run to the next time after now. A run missed while no server was up
    therefore runs once, not once per missed time. Another server that saw
    the same due schedule finds the row changed and gets False."""
    with closing(database.connect()) as db, db:
        changed = db.execute(
            """UPDATE schedules SET next_run = ?, last_status = 'running', last_run = ?
               WHERE id = ? AND enabled = 1 AND next_run <= ?
                 AND (last_status IS NULL OR last_status != 'running')""",
            (next_run(schedule.repeat, now), now, schedule.id, now),
        ).rowcount
    return changed == 1


def finish(schedule_id: str, status: str, conversation_id: str | None) -> None:
    """Record how a run ended: 'ok' or 'failed', and the chat it made."""
    with closing(database.connect()) as db, db:
        db.execute(
            "UPDATE schedules SET last_status = ?, last_conversation = ? WHERE id = ?",
            (status, conversation_id, schedule_id),
        )


def fail_stuck(now: float) -> int:
    """Runs still 'running' after STUCK_AFTER died with their server: mark them
    failed, so the schedule runs again. Returns how many."""
    with closing(database.connect()) as db, db:
        return db.execute(
            """UPDATE schedules SET last_status = 'failed'
               WHERE last_status = 'running' AND last_run < ?""",
            (now - STUCK_AFTER,),
        ).rowcount
