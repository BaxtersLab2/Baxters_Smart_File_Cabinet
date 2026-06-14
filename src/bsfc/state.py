"""System state and schedule rules reader/writer (C-3)."""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

from bsfc.config import BSFCConfig, TIMESTAMP_FORMAT
from bsfc.errors import StateError


def _parse_kv(path: Path) -> dict[str, str]:
    """Parse a key = value text file. Returns empty dict if file is missing."""
    if not path.exists():
        return {}
    data: dict[str, str] = {}
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if "=" in line:
                k, _, v = line.partition("=")
                data[k.strip()] = v.strip()
    except OSError as exc:
        raise StateError(f"Cannot read {path}: {exc}") from exc
    return data


def _write_kv(path: Path, data: dict[str, str]) -> None:
    """Write a key = value text file."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        lines = [f"{k} = {v}\n" for k, v in data.items()]
        path.write_text("".join(lines), encoding="utf-8")
    except OSError as exc:
        raise StateError(f"Cannot write {path}: {exc}") from exc


class SystemState:
    """Immutable snapshot of system_state.txt."""

    def __init__(
        self,
        state: str = "OFF",
        last_changed: str = "",
        schedule_enabled: bool = False,
        next_scheduled_run: str = "none",
        manual_run_requested: bool = False,
    ) -> None:
        self.state = state
        self.last_changed = last_changed
        self.schedule_enabled = schedule_enabled
        self.next_scheduled_run = next_scheduled_run
        self.manual_run_requested = manual_run_requested

    # Alias used by main loop
    @property
    def current_state(self) -> str:
        return self.state.upper()

    def refresh(self, config: BSFCConfig) -> "SystemState":
        """Return a freshly loaded SystemState from disk."""
        return SystemState.load(config)

    @classmethod
    def load(cls, config: BSFCConfig) -> "SystemState":
        data = _parse_kv(config.system_state_file)
        return cls(
            state=data.get("state", "OFF"),
            last_changed=data.get("last_changed", ""),
            schedule_enabled=data.get("schedule_enabled", "false").lower() == "true",
            next_scheduled_run=data.get("next_scheduled_run", "none"),
            manual_run_requested=data.get("manual_run_requested", "false").lower() == "true",
        )

    @classmethod
    def save(cls, state: "SystemState", config: BSFCConfig) -> None:
        data = {
            "state": state.state,
            "last_changed": datetime.now().strftime(TIMESTAMP_FORMAT),
            "schedule_enabled": str(state.schedule_enabled).lower(),
            "next_scheduled_run": state.next_scheduled_run,
            "manual_run_requested": str(state.manual_run_requested).lower(),
        }
        _write_kv(config.system_state_file, data)


class ScheduleRules:
    """Snapshot of schedule_rules.txt — the config the GUI's Schedule tab writes.

    Modes (case-insensitive): "none" | "daily" | "weekly" | "interval".
    `schedule_day` may be a single day or a comma-separated list (e.g. "Monday,Friday").
    `last_fired` is the timestamp of the most recent scheduled run, used to fire a
    daily/weekly job at most once per window and to pace interval jobs.
    """

    def __init__(
        self,
        schedule_mode: str = "none",
        schedule_time: str = "00:00",
        schedule_day: str = "Monday",
        schedule_interval_hours: int = 24,
        schedule_enabled: bool = False,
        last_fired: str = "",
    ) -> None:
        self.schedule_mode = schedule_mode
        self.schedule_time = schedule_time
        self.schedule_day = schedule_day
        self.schedule_interval_hours = schedule_interval_hours
        self.schedule_enabled = schedule_enabled
        self.last_fired = last_fired

    @classmethod
    def load(cls, config: BSFCConfig) -> "ScheduleRules":
        data = _parse_kv(config.schedule_rules_file)
        try:
            interval = int(data.get("schedule_interval_hours", "24") or 24)
        except ValueError:
            interval = 24
        return cls(
            schedule_mode=data.get("schedule_mode", "none"),
            schedule_time=data.get("schedule_time", "00:00"),
            schedule_day=data.get("schedule_day", "Monday"),
            schedule_interval_hours=interval,
            schedule_enabled=data.get("schedule_enabled", "false").lower() == "true",
            last_fired=data.get("schedule_last_fired", ""),
        )

    @classmethod
    def save(cls, rules: "ScheduleRules", config: BSFCConfig) -> None:
        # Merge into the existing file so GUI-only keys (workflow, source/backup
        # folders, etc.) are preserved rather than clobbered.
        data = _parse_kv(config.schedule_rules_file)
        data.update({
            "schedule_mode": rules.schedule_mode,
            "schedule_time": rules.schedule_time,
            "schedule_day": rules.schedule_day,
            "schedule_interval_hours": str(rules.schedule_interval_hours),
            "schedule_enabled": str(rules.schedule_enabled).lower(),
            "schedule_last_fired": rules.last_fired,
        })
        _write_kv(config.schedule_rules_file, data)

    # ── Scheduling logic ──────────────────────────────────────────────────────

    def permits_now(self, now: datetime | None = None) -> bool:
        """Whether a scheduled run is due right now.

        When scheduling is disabled the cabinet runs every active cycle
        (continuous watch). When enabled, returns True only when the configured
        window/interval is due and hasn't already fired for it.
        """
        if not self.schedule_enabled:
            return True
        now = now or datetime.now()
        mode = self.schedule_mode.strip().lower()
        last = self._parse_last_fired()

        if mode in ("none", ""):
            return True

        if mode == "interval":
            if last is None:
                return True
            return now >= last + timedelta(hours=max(1, self.schedule_interval_hours))

        if mode == "daily":
            target = self._target_time(now)
            if now < target:
                return False
            return last is None or last < target

        if mode == "weekly":
            if not self._day_matches(now):
                return False
            target = self._target_time(now)
            if now < target:
                return False
            return last is None or last < target

        return True  # unknown mode → don't block

    def mark_fired(self, config: BSFCConfig, now: datetime | None = None) -> None:
        """Record that a scheduled run just happened (persisted to disk)."""
        self.last_fired = (now or datetime.now()).strftime(TIMESTAMP_FORMAT)
        ScheduleRules.save(self, config)

    # ── Helpers ──────────────────────────────────────────────────────────────

    def _target_time(self, now: datetime) -> datetime:
        """Today's run time (schedule_time) as a datetime."""
        try:
            hh, mm = (self.schedule_time or "00:00").split(":")
            return now.replace(hour=int(hh), minute=int(mm), second=0, microsecond=0)
        except (ValueError, AttributeError):
            return now.replace(hour=0, minute=0, second=0, microsecond=0)

    def _day_matches(self, now: datetime) -> bool:
        days = {d.strip().lower() for d in self.schedule_day.split(",") if d.strip()}
        return now.strftime("%A").lower() in days

    def _parse_last_fired(self) -> datetime | None:
        if not self.last_fired:
            return None
        for fmt in (TIMESTAMP_FORMAT, "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S"):
            try:
                return datetime.strptime(self.last_fired, fmt)
            except ValueError:
                continue
        try:
            return datetime.fromisoformat(self.last_fired)
        except ValueError:
            return None
