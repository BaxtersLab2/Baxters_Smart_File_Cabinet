"""Logging engine for Baxters Smart File Cabinet (C-3)."""

from __future__ import annotations

import threading
from datetime import datetime
from pathlib import Path

from bsfc.config import BSFCConfig, LOG_MAX_BYTES, TIMESTAMP_FORMAT


class BSFCLogger:
    """Centralised logging engine. Thread-safe via per-file locks."""

    def __init__(self, config: BSFCConfig) -> None:
        self._config = config
        self._action_lock = threading.Lock()
        self._error_lock = threading.Lock()
        self._audit_lock = threading.Lock()
        # Ensure log directory exists
        config.logs_dir.mkdir(parents=True, exist_ok=True)

    # ── Public methods ───────────────────────────────────────────────────────

    def log_action(self, subsystem: str, action: str, file: str, details: str = "") -> None:
        ts = self._ts()
        line = f"[{ts}] [{subsystem}] [{action}] [{file}] [{details}]\n"
        self._write(self._config.actions_log, line, self._action_lock)

    def log_error(self, subsystem: str, description: str) -> None:
        ts = self._ts()
        line = f"[{ts}] [{subsystem}] ERROR: {description}\n"
        self._write(self._config.errors_log, line, self._error_lock)

    def log_audit(self, event: str, details: str = "") -> None:
        ts = self._ts()
        line = f"[{ts}] {event} {details}\n"
        self._write(self._config.audit_log, line, self._audit_lock)

    def log_info(self, message: str) -> None:
        self.log_action("bsfc", "info", "", message)

    def log_debug(self, message: str) -> None:
        self.log_action("bsfc", "debug", "", message)

    def log_run(self, result: object) -> None:
        """Log a run result summary (accepts RunResult or any object with summary attr)."""
        summary = getattr(result, "summary", str(result))
        self.log_action("orchestrator", "run_complete", "", summary)

    # ── Internal ─────────────────────────────────────────────────────────────

    @staticmethod
    def _ts() -> str:
        return datetime.now().strftime(TIMESTAMP_FORMAT)

    def _write(self, log_path: Path, line: str, lock: threading.Lock) -> None:
        with lock:
            try:
                if log_path.exists() and log_path.stat().st_size >= LOG_MAX_BYTES:
                    self._rotate(log_path)
                log_path.parent.mkdir(parents=True, exist_ok=True)
                with log_path.open("a", encoding="utf-8") as f:
                    f.write(line)
            except OSError:
                pass  # Never crash because of logging failure

    def _rotate(self, log_path: Path) -> None:
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        archive = log_path.with_name(f"{log_path.stem}_archive_{ts}{log_path.suffix}")
        try:
            log_path.rename(archive)
        except OSError:
            pass
