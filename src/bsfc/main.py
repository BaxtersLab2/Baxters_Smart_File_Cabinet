"""Main entry point — argument parsing, setup, and main loop (H-2)."""

from __future__ import annotations

import argparse
import json
import os
import signal
import sys
import time
from pathlib import Path
from typing import Any


class _SingleInstanceLock:
    """Cross-platform single-instance guard.

    On Windows a named kernel mutex is used.
    On POSIX an exclusive flock on a temp file is used.
    The lock is held for the lifetime of the process; the OS releases it
    automatically on exit, so explicit release is optional.
    """

    _MUTEX_NAME = "Global\\bsfc_single_instance"

    def __init__(self) -> None:
        self._mutex = None   # Windows
        self._lockfile = None  # POSIX

    def acquire(self) -> bool:
        """Return True if this is the first instance, False if one is already running."""
        if sys.platform == "win32":
            return self._acquire_win32()
        return self._acquire_posix()

    def _acquire_win32(self) -> bool:
        import ctypes
        import ctypes.wintypes
        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        self._mutex = kernel32.CreateMutexW(None, True, self._MUTEX_NAME)
        # ERROR_ALREADY_EXISTS == 183
        return kernel32.GetLastError() != 183

    def _acquire_posix(self) -> bool:
        import fcntl
        import tempfile
        lock_path = Path(tempfile.gettempdir()) / "bsfc.lock"
        try:
            self._lockfile = open(lock_path, "w", encoding="utf-8")  # noqa: SIM115
            fcntl.flock(self._lockfile, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self._lockfile.write(str(os.getpid()))
            self._lockfile.flush()
            return True
        except OSError:
            if self._lockfile:
                self._lockfile.close()
                self._lockfile = None
            return False

from bsfc import __version__, __app_name__
from bsfc.config import BSFCConfig
from bsfc.logger import BSFCLogger
from bsfc.orchestrator import Orchestrator, RunResult
from bsfc.state import ScheduleRules, SystemState


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """
    CLI flags per spec H-2:
      --config PATH    : Path to bsfc_config.json (default: ~/.config/bsfc/bsfc_config.json)
      --once           : Process once and exit (no loop)
      --source PATH    : Override watched directory
      --library PATH   : Override library root
      --verbose        : Set log level to DEBUG
      --version        : Print version, exit
      --no-comfyui     : Disable ComfyUI even if server is available
    """
    parser = argparse.ArgumentParser(
        prog="bsfc",
        description=f"{__app_name__} v{__version__}",
    )
    parser.add_argument(
        "--config",
        metavar="PATH",
        default=None,
        help="Path to bsfc_config.json (default: ~/.config/bsfc/bsfc_config.json)",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="Process once and exit (no daemon loop)",
    )
    parser.add_argument(
        "--source",
        metavar="PATH",
        default=None,
        help="Override watched directory",
    )
    parser.add_argument(
        "--library",
        metavar="PATH",
        default=None,
        help="Override library root",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Set log level to DEBUG",
    )
    parser.add_argument(
        "--version", "-V",
        action="version",
        version=f"{__app_name__} {__version__}",
    )
    parser.add_argument(
        "--no-comfyui",
        action="store_true",
        help="Disable ComfyUI even if server is available",
    )
    parser.add_argument(
        "--ui",
        action="store_true",
        help="Launch the PyQt6 control panel (GUI mode)",
    )
    return parser.parse_args(argv)


def setup(args: argparse.Namespace) -> tuple:
    """
    Per spec H-2: returns (config, logger, state, client).
    1. Load or create BSFCConfig from args.config.
    2. Override config fields from CLI args (source, library).
    3. Initialize BSFCLogger.
    4. Initialize SystemState.
    5. If not --no-comfyui: create ComfyUIClient, ping().
    """
    # Resolve config path
    if args.config:
        config_path = Path(args.config).expanduser().resolve()
        # Use config file's parent as project root
        project_root = config_path.parent
    else:
        project_root = Path.cwd()

    config = BSFCConfig(project_root)
    config.ensure_directories()

    # Override from CLI
    if args.source:
        config._intake_override = Path(args.source).expanduser().resolve()
    if args.library:
        config._library_override = Path(args.library).expanduser().resolve()

    errors = config.validate()
    if errors:
        for err in errors:
            print(f"[BSFC] Config warning: {err}", file=sys.stderr)

    logger = BSFCLogger(config)
    if args.verbose:
        logger.log_info("Verbose mode enabled")

    logger.log_info(f"{__app_name__} v{__version__} starting — project={project_root}")

    # Load system state
    state = SystemState.load(config)

    # Optional ComfyUI client
    client: Any = None
    if not args.no_comfyui:
        try:
            from bsfc.comfyui_client import ComfyUIClient
            c = ComfyUIClient(config, logger)
            if c.ping():
                client = c
                logger.log_info("ComfyUI connected")
            else:
                logger.log_info("ComfyUI not available — running without AI enhancement")
        except Exception as exc:
            logger.log_error("main", f"ComfyUI init error: {exc}")
    else:
        logger.log_info("ComfyUI disabled via --no-comfyui")

    return config, logger, state, client


def write_status_file(path: Path, result: RunResult) -> None:
    """
    Write last run result as JSON to the status file per spec H-2:
    {
        "last_run": "<ISO timestamp>",
        "processed": int,
        "duplicates": int,
        "junk": int,
        "errors": int
    }
    """
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        data = {
            "last_run": result.end_time.isoformat() if result.end_time else None,
            "processed": result.processed,
            "duplicates": result.duplicates,
            "junk": result.junk,
            "errors": result.errors,
        }
        path.write_text(
            json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8"
        )
    except OSError:
        pass


def main_loop(
    orchestrator: Orchestrator,
    state: SystemState,
    config: BSFCConfig,
    logger: BSFCLogger,
) -> None:
    """
    Main processing loop per spec H-2:
    while True:
        state.refresh()
        if state == "active": check schedule, run if permitted
        elif state == "paused": skip
        sleep(poll_interval)
    """
    _shutdown = [False]

    def _handle_signal(sig: int, _frame: object) -> None:
        logger.log_info(f"Received signal {sig} — shutting down")
        _shutdown[0] = True

    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)

    while not _shutdown[0]:
        state = state.refresh(config)
        current = state.current_state
        if current == "ON" or current == "ACTIVE":
            rules = ScheduleRules.load(config)
            manual = state.manual_run_requested
            # A manual run always proceeds; otherwise the schedule decides.
            if manual or rules.permits_now():
                result = orchestrator.run(config.watched_dir)
                write_status_file(config.status_file_path, result)
                if manual:
                    state.manual_run_requested = False
                    SystemState.save(state, config)
                elif rules.schedule_enabled:
                    # Record the firing so a daily/weekly job runs once per window.
                    rules.mark_fired(config)
            else:
                logger.log_info("Schedule: outside active window")
        elif current == "PAUSED":
            logger.log_info("Paused — skipping cycle")
        else:
            # OFF (or unknown): the master switch is off — stay idle until the
            # GUI/state file turns the cabinet ON.
            logger.log_info(f"System is {current} — idle (enable it to process)")

        time.sleep(config.poll_interval_seconds)


def launch_ui(config: BSFCConfig, logger: BSFCLogger) -> None:
    """Launch the PyQt6 control panel."""
    try:
        from bsfc.gui.panel import BSFCPanel
        from PyQt6.QtWidgets import QApplication
        import sys as _sys
        app = QApplication.instance() or QApplication(_sys.argv)
        panel = BSFCPanel(config, logger)
        panel.show()
        app.exec()
    except ImportError as exc:
        logger.log_error("main", f"UI not available: {exc}")


def main(argv: list[str] | None = None) -> int:
    """
    Per spec H-2:
    args = parse_args()
    config, logger, state, client = setup(args)
    orchestrator = Orchestrator(config, logger, state, client)
    orchestrator.build_pipeline()
    if args.once: run once. else: main_loop.
    """
    # ---- Single-instance guard ----
    _lock = _SingleInstanceLock()
    if not _lock.acquire():
        print(
            "[BSFC] Another instance is already running. Exiting.",
            file=sys.stderr,
        )
        return 1

    args = parse_args(argv)
    config, logger, state, client = setup(args)

    orchestrator = Orchestrator(config, logger, state, client)
    orchestrator.build_pipeline()

    logger.log_info(f"BSFC started — watching {config.watched_dir}")

    if args.ui:
        launch_ui(config, logger)
    elif args.once:
        result = orchestrator.run(config.watched_dir)
        write_status_file(config.status_file_path, result)
    else:
        main_loop(orchestrator, state, config, logger)

    logger.log_info("BSFC exiting normally")
    return 0


if __name__ == "__main__":
    sys.exit(main())
