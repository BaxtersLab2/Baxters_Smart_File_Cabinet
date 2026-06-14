"""Tests for SystemState and ScheduleRules (C-3)."""

from datetime import datetime, timedelta

from bsfc.config import TIMESTAMP_FORMAT
from bsfc.state import SystemState, ScheduleRules, _parse_kv, _write_kv


def test_system_state_defaults(config):
    state = SystemState.load(config)
    assert hasattr(state, "state")
    assert hasattr(state, "schedule_enabled")


def test_system_state_round_trip(config):
    state = SystemState.load(config)
    state.state = "running"
    state.schedule_enabled = True
    SystemState.save(state, config)

    loaded = SystemState.load(config)
    assert loaded.state == "running"
    assert loaded.schedule_enabled is True


def test_schedule_rules_round_trip(config):
    rules = ScheduleRules.load(config)
    rules.schedule_mode = "daily"
    rules.schedule_interval_hours = 12
    ScheduleRules.save(rules, config)

    loaded = ScheduleRules.load(config)
    assert loaded.schedule_mode == "daily"
    assert loaded.schedule_interval_hours == 12


def test_current_state_uppercase(config):
    state = SystemState.load(config)
    state.state = "idle"
    assert state.current_state == "IDLE"


# ── Scheduling logic ─────────────────────────────────────────────────────────

def test_schedule_disabled_permits_always(config):
    # Scheduling off → continuous watch (every active cycle permitted).
    rules = ScheduleRules(schedule_enabled=False, schedule_mode="daily")
    assert rules.permits_now() is True


def test_schedule_none_mode_permits(config):
    rules = ScheduleRules(schedule_enabled=True, schedule_mode="none")
    assert rules.permits_now() is True


def test_schedule_interval(config):
    now = datetime(2026, 6, 13, 12, 0, 0)
    rules = ScheduleRules(
        schedule_enabled=True, schedule_mode="interval", schedule_interval_hours=6
    )
    assert rules.permits_now(now) is True  # never fired → due
    rules.last_fired = (now - timedelta(hours=2)).strftime(TIMESTAMP_FORMAT)
    assert rules.permits_now(now) is False  # only 2h since last run
    rules.last_fired = (now - timedelta(hours=7)).strftime(TIMESTAMP_FORMAT)
    assert rules.permits_now(now) is True  # 7h ≥ 6h interval


def test_schedule_daily(config):
    rules = ScheduleRules(
        schedule_enabled=True, schedule_mode="Daily", schedule_time="09:00"
    )
    assert rules.permits_now(datetime(2026, 6, 13, 8, 0, 0)) is False  # before window
    assert rules.permits_now(datetime(2026, 6, 13, 10, 0, 0)) is True   # after, unfired
    rules.last_fired = datetime(2026, 6, 13, 10, 5, 0).strftime(TIMESTAMP_FORMAT)
    assert rules.permits_now(datetime(2026, 6, 13, 11, 0, 0)) is False  # already fired today
    assert rules.permits_now(datetime(2026, 6, 14, 9, 30, 0)) is True   # next day, due again


def test_schedule_weekly(config):
    scheduled_day = datetime(2026, 6, 15, 10, 0, 0)   # after the 09:00 window
    other_day = datetime(2026, 6, 16, 10, 0, 0)       # next day → different weekday
    rules = ScheduleRules(
        schedule_enabled=True, schedule_mode="Weekly", schedule_time="09:00",
        schedule_day=scheduled_day.strftime("%A"),
    )
    assert rules.permits_now(scheduled_day) is True
    assert rules.permits_now(other_day) is False


def test_schedule_mark_fired_preserves_gui_keys(config):
    # A GUI-only key must survive a daemon-side save/mark_fired.
    _write_kv(config.schedule_rules_file, {"schedule_workflow": "Full Clean"})
    rules = ScheduleRules.load(config)
    rules.schedule_mode = "daily"
    rules.schedule_enabled = True
    rules.mark_fired(config)

    data = _parse_kv(config.schedule_rules_file)
    assert data["schedule_workflow"] == "Full Clean"
    assert data["schedule_last_fired"]
    assert ScheduleRules.load(config).last_fired == rules.last_fired
