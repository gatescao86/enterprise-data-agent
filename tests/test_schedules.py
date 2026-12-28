"""Tests for schedules.py: when runs happen, storage, and claiming a run once."""

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from data_agent import projects, schedules, workspace

NY = "America/New_York"


@pytest.fixture(autouse=True)
def tmp_workspace(tmp_path, monkeypatch):
    monkeypatch.setattr(workspace, "ROOT", tmp_path)


def at(text: str, zone: str = NY) -> float:
    """'2026-03-02 10:00' in `zone`, as seconds since 1970."""
    return datetime.strptime(text, "%Y-%m-%d %H:%M").replace(tzinfo=ZoneInfo(zone)).timestamp()


def shown(seconds: float, zone: str = NY) -> str:
    return datetime.fromtimestamp(seconds, ZoneInfo(zone)).strftime("%Y-%m-%d %H:%M")


def repeat(frequency: str, time: str = "09:00", zone: str = NY, **fields) -> dict:
    return schedules.check(frequency, time, zone, **fields)


# ---- When ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "setting, now, expected",
    [
        # Daily: later today, or tomorrow if the time has passed (or is now).
        (repeat("daily"), "2026-03-02 08:00", "2026-03-02 09:00"),
        (repeat("daily"), "2026-03-02 09:00", "2026-03-03 09:00"),
        (repeat("daily"), "2026-12-31 10:00", "2027-01-01 09:00"),
        # Weekly on Wednesday (2026-03-02 is a Monday).
        (repeat("weekly", weekday=2), "2026-03-02 10:00", "2026-03-04 09:00"),
        (repeat("weekly", weekday=0), "2026-03-02 10:00", "2026-03-09 09:00"),
        # Monthly on the 15th, rolling over the year end.
        (repeat("monthly", day=15), "2026-03-02 10:00", "2026-03-15 09:00"),
        (repeat("monthly", day=15), "2026-12-15 09:30", "2027-01-15 09:00"),
        # Quarterly: January, April, July, October only.
        (repeat("quarterly", day=15), "2026-02-20 10:00", "2026-04-15 09:00"),
        (repeat("quarterly", day=15), "2026-04-15 08:59", "2026-04-15 09:00"),
        (repeat("quarterly", day=15), "2026-11-01 10:00", "2027-01-15 09:00"),
        # A day the month doesn't have: its last day.
        (repeat("monthly", day=31), "2026-02-10 10:00", "2026-02-28 09:00"),
        (repeat("monthly", day=31), "2028-02-10 10:00", "2028-02-29 09:00"),  # leap year
        (repeat("monthly", day=31), "2026-02-28 09:30", "2026-03-31 09:00"),
        (repeat("monthly", day=31), "2026-04-01 10:00", "2026-04-30 09:00"),
        (repeat("monthly", day=31), "2026-01-30 10:00", "2026-01-31 09:00"),
        (repeat("quarterly", day=31), "2026-04-01 10:00", "2026-04-30 09:00"),
    ],
)
def test_next_run(setting, now, expected):
    assert shown(schedules.next_run(setting, at(now))) == expected


def test_nine_stays_nine_across_daylight_saving():
    # New York's clocks go forward at 2:00 on 2026-03-08: 9:00 is 14:00 UTC
    # the day before and 13:00 UTC that day. The local time must not move.
    before = schedules.next_run(repeat("daily"), at("2026-03-06 10:00"))
    after = schedules.next_run(repeat("daily"), before)
    assert (shown(before), shown(after)) == ("2026-03-07 09:00", "2026-03-08 09:00")
    assert after - before == 23 * 3600  # that local day was an hour short


def test_the_time_zone_decides_the_moment():
    now = at("2026-03-02 06:00", "UTC")
    tokyo = schedules.next_run(repeat("daily", zone="Asia/Tokyo"), now)
    new_york = schedules.next_run(repeat("daily"), now)
    assert shown(tokyo, "Asia/Tokyo") == "2026-03-03 09:00"  # 15:00 there already
    assert shown(new_york) == "2026-03-02 09:00"  # 01:00 there
    assert tokyo != new_york


@pytest.mark.parametrize(
    "fields, error",
    [
        ({"frequency": "hourly"}, "frequency must be one of"),
        ({"time": "9am"}, "time must be HH:MM"),
        ({"time": "24:00"}, "time must be HH:MM"),
        ({"timezone": "Mars/Base"}, "Unknown time zone"),
        ({"frequency": "weekly", "weekday": 7}, "weekday must be 0"),
        ({"frequency": "monthly", "day": 32}, "day must be 1 to 31"),
        ({"frequency": "quarterly", "day": 0}, "day must be 1 to 31"),
    ],
)
def test_bad_settings_are_refused(fields, error):
    setting = {"frequency": "daily", "time": "09:00", "timezone": NY, **fields}
    with pytest.raises(ValueError, match=error):
        schedules.check(**setting)


def test_check_fills_in_and_drops_fields():
    assert repeat("weekly", "8:30") == {
        "frequency": "weekly",
        "time": "08:30",
        "timezone": NY,
        "weekday": 0,  # Monday unless given
        "day": None,
    }
    assert repeat("daily", weekday=3, day=9)["weekday"] is None  # not used by daily


def test_change_keeps_what_is_not_changed():
    current = repeat("weekly", weekday=4)
    assert schedules.change(current) is None
    assert schedules.change(current, time="07:00") == {**current, "time": "07:00"}
    # A new frequency doesn't keep the old weekday.
    assert schedules.change(current, frequency="monthly", day=15)["weekday"] is None


def test_describe():
    assert schedules.describe(repeat("daily", "07:05")) == "Daily at 7:05"
    assert schedules.describe(repeat("weekly", weekday=0)) == "Weekly on Monday at 9:00"
    assert schedules.describe(repeat("monthly", day=3)) == "Monthly on day 3 at 9:00"
    assert schedules.describe(repeat("quarterly", "08:00", day=15)) == (
        "Quarterly (Jan, Apr, Jul, Oct) on day 15 at 8:00"
    )


# ---- Storage and running -------------------------------------------------------


def new_schedule() -> schedules.Schedule:
    project = projects.create("Deposits – Georgia", industry="banking")
    return schedules.create(
        project.id, "banking", "deposit-market-share", {"state": "Georgia"}, repeat("daily")
    )


def make_due(schedule: schedules.Schedule) -> None:
    schedules.run_soon(schedule.id)


def test_create_get_list_update_delete():
    schedule = new_schedule()
    assert schedules.get(schedule.id) == schedule
    assert schedule.next_run > 0 and schedule.enabled

    changed = schedules.update(schedule.id, repeat=repeat("monthly", day=5), inputs={"state": "FL"})
    assert (changed.frequency, changed.day, changed.inputs) == ("monthly", 5, {"state": "FL"})
    assert schedules.get(schedule.id) == changed

    paused = schedules.update(schedule.id, enabled=False)
    assert not paused.enabled and schedules.list_all()[-1].id == schedule.id
    assert schedules.update("nope", enabled=True) is None

    assert schedules.delete(schedule.id) and not schedules.delete(schedule.id)
    assert schedules.list_all() == []


def test_only_due_enabled_schedules_are_due():
    schedule = new_schedule()
    assert schedules.due(schedule.next_run - 1) == []
    assert [s.id for s in schedules.due(schedule.next_run)] == [schedule.id]
    schedules.update(schedule.id, enabled=False)
    assert schedules.due(schedule.next_run + 1) == []


def test_a_due_schedule_is_claimed_once_and_moves_on():
    schedule = new_schedule()
    make_due(schedule)
    [due] = schedules.due(schedule.next_run + 10**9)

    now = due.next_run + 1
    assert schedules.claim(due, now)
    assert not schedules.claim(due, now)  # another server, same moment: no
    claimed = schedules.get(schedule.id)
    assert claimed.last_status == "running" and claimed.last_run == now
    assert claimed.next_run > now  # the next time, not every missed one
    assert schedules.due(now) == []  # running: not due again

    schedules.finish(schedule.id, "ok", "chat1")
    finished = schedules.get(schedule.id)
    assert (finished.last_status, finished.last_conversation) == ("ok", "chat1")


def test_a_long_missed_run_runs_once():
    schedule = new_schedule()
    a_month_later = schedule.next_run + 30 * 24 * 3600
    assert schedules.claim(schedule, a_month_later)
    schedules.finish(schedule.id, "ok", None)
    assert schedules.due(a_month_later) == []  # not 30 more


def test_a_stuck_run_counts_as_failed_after_two_hours():
    schedule = new_schedule()
    assert schedules.claim(schedule, schedule.next_run)
    assert schedules.fail_stuck(schedule.next_run + 60) == 0
    assert schedules.fail_stuck(schedule.next_run + schedules.STUCK_AFTER + 1) == 1
    assert schedules.get(schedule.id).last_status == "failed"
