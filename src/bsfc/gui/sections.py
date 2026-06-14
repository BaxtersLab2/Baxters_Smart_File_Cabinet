"""Panel Sections — the 5 spec sections and state file bindings (I-2)."""

from __future__ import annotations

import subprocess
import sys
import traceback
from datetime import datetime
from pathlib import Path

from bsfc.config import BSFCConfig, TIMESTAMP_FORMAT
from bsfc.state import SystemState

try:
    from PyQt6.QtWidgets import (
        QGroupBox, QVBoxLayout, QHBoxLayout, QLabel,
        QPushButton, QComboBox, QWidget, QCheckBox,
        QTimeEdit, QSpinBox, QScrollArea, QLineEdit,
        QProgressBar, QSizePolicy,
    )
    from PyQt6.QtCore import Qt, QTimer, QTime, QUrl
    from PyQt6.QtGui import QDesktopServices, QShortcut, QKeySequence
    _PYQT6_AVAILABLE = True
except ImportError:
    _PYQT6_AVAILABLE = False


# ---------------------------------------------------------------------------
# Helper: StateFileIO — read/write INI-style key=value per spec I-2
# ---------------------------------------------------------------------------

def _parse_kv(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}
    data: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if "=" in line:
            k, _, v = line.partition("=")
            data[k.strip()] = v.strip()
    return data


def _write_kv(path: Path, data: dict[str, str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [f"{k} = {v}\n" for k, v in data.items()]
    path.write_text("".join(lines), encoding="utf-8")


def _update_kv(path: Path, updates: dict[str, str]) -> None:
    data = _parse_kv(path)
    data.update(updates)
    _write_kv(path, data)


def _audit_log(config: BSFCConfig, action: str, value: str = "") -> None:
    """Append to audit.log per spec I-2."""
    log_path = config.audit_log
    log_path.parent.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().isoformat(timespec="seconds")
    entry = f"[{ts}] UI ACTION: {action}"
    if value:
        entry += f" (value: {value})"
    with open(log_path, "a", encoding="utf-8") as fh:
        fh.write(entry + "\n")


class StateFileIO:
    """Read/write helper wrapping SystemState for the UI."""

    def __init__(self, config: BSFCConfig) -> None:
        self._config = config

    def get_state(self) -> SystemState:
        return SystemState.load(self._config)

    def save_state(self, state: SystemState) -> None:
        SystemState.save(state, self._config)


# ---------------------------------------------------------------------------
# Section 1: SystemStateSection
# ---------------------------------------------------------------------------

class SystemStateSection(QGroupBox if _PYQT6_AVAILABLE else object):
    """ON/OFF/PAUSED state control with indicator light. Per spec I-2."""

    def __init__(self, config: "BSFCConfig") -> None:
        if not _PYQT6_AVAILABLE:
            return
        super().__init__("System State")
        self._config = config

        layout = QVBoxLayout(self)

        row = QHBoxLayout()
        self._state_combo = QComboBox()
        self._state_combo.addItems(["OFF", "ON", "PAUSED"])
        row.addWidget(self._state_combo)

        self._indicator = QWidget()
        self._indicator.setFixedSize(12, 12)
        self._indicator.setStyleSheet(
            "background: #FF4444; border-radius: 6px;"
        )
        row.addWidget(self._indicator)
        layout.addLayout(row)

        apply_btn = QPushButton("APPLY STATE")
        apply_btn.clicked.connect(self._apply)
        layout.addWidget(apply_btn)

        self._refresh()

    def _refresh(self) -> None:
        state = SystemState.load(self._config)
        idx = {"OFF": 0, "ON": 1, "PAUSED": 2}.get(state.current_state, 0)
        self._state_combo.setCurrentIndex(idx)
        self._update_indicator(state.current_state)

    def _update_indicator(self, state_str: str) -> None:
        colors = {"ON": "#00FF88", "PAUSED": "#FFD600", "OFF": "#FF4444"}
        c = colors.get(state_str.upper(), "#FF4444")
        self._indicator.setStyleSheet(
            f"background: {c}; border-radius: 6px;"
        )

    def _apply(self) -> None:
        val = self._state_combo.currentText()
        _update_kv(self._config.system_state_file, {
            "state": val,
            "last_changed": datetime.now().strftime(TIMESTAMP_FORMAT),
        })
        _audit_log(self._config, "state_change", val)
        self._update_indicator(val)


# ---------------------------------------------------------------------------
# Section 2: ManualControlSection
# ---------------------------------------------------------------------------

class ManualControlSection(QGroupBox if _PYQT6_AVAILABLE else object):
    """RUN NOW + OPEN LOGS per spec I-2."""

    def __init__(self, config: "BSFCConfig") -> None:
        if not _PYQT6_AVAILABLE:
            return
        super().__init__("Manual Control")
        self._config = config

        layout = QVBoxLayout(self)

        run_btn = QPushButton("RUN NOW")
        run_btn.clicked.connect(self._run)
        layout.addWidget(run_btn)

        # CTRL+ENTER hotkey per spec I-2
        try:
            shortcut = QShortcut(QKeySequence("Ctrl+Return"), self)
            shortcut.activated.connect(self._run)
        except Exception:
            pass

        logs_btn = QPushButton("OPEN LOGS")
        logs_btn.clicked.connect(self._open_logs)
        layout.addWidget(logs_btn)

    def _run(self) -> None:
        _update_kv(self._config.system_state_file, {
            "manual_run_requested": "true",
        })
        _audit_log(self._config, "manual_run_requested")

    def _open_logs(self) -> None:
        QDesktopServices.openUrl(
            QUrl.fromLocalFile(str(self._config.logs_dir))
        )


# ---------------------------------------------------------------------------
# Section 3: SchedulingSection
# ---------------------------------------------------------------------------

class SchedulingSection(QGroupBox if _PYQT6_AVAILABLE else object):
    """Schedule one of the 5 workflows to run automatically.

    Settings are persisted to the schedule_rules KV file.
    A 60-second QTimer fires jobs when the configured time arrives.
    """

    _WORKFLOWS = [
        "Sort Folder",
        "Clean Folder",
        "Find True Duplicates",
        "Archive Stale Items",
        "Backup & Catalog",
    ]

    def __init__(self, config: "BSFCConfig") -> None:
        if not _PYQT6_AVAILABLE:
            return
        super().__init__("Scheduling")
        self._config = config
        self._source_folder: Path | None = None
        self._backup_dest:   Path | None = None
        self._last_fired:    str = ""   # ISO date+time of last auto-run

        layout = QVBoxLayout(self)
        layout.setSpacing(6)

        # ── Enable toggle ─────────────────────────────────────────────────
        enable_row = QHBoxLayout()
        enable_row.addWidget(QLabel("Enable auto-run:"))
        self._enable_chk = QCheckBox()
        enable_row.addWidget(self._enable_chk)
        enable_row.addStretch()
        layout.addLayout(enable_row)

        # ── Workflow selector ─────────────────────────────────────────────
        wf_row = QHBoxLayout()
        wf_row.addWidget(QLabel("Workflow:"))
        self._wf_combo = QComboBox()
        self._wf_combo.addItems(self._WORKFLOWS)
        self._wf_combo.currentTextChanged.connect(self._on_workflow_change)
        wf_row.addWidget(self._wf_combo, 1)
        layout.addLayout(wf_row)

        # ── Source folder picker ──────────────────────────────────────────
        src_row = QHBoxLayout()
        self._src_lbl = QLabel("Folder: (none)")
        self._src_lbl.setStyleSheet("color: rgba(0,0,0,0.50); font-size: 10px;")
        self._src_lbl.setWordWrap(True)
        btn_src = QPushButton("Pick…")
        btn_src.clicked.connect(self._pick_source)
        src_row.addWidget(self._src_lbl, 1)
        src_row.addWidget(btn_src)
        layout.addLayout(src_row)

        # ── Backup destination (Backup workflow only) ─────────────────────
        self._dest_widget = QWidget()
        dest_row = QHBoxLayout(self._dest_widget)
        dest_row.setContentsMargins(0, 0, 0, 0)
        self._dst_lbl = QLabel("Destination: (none)")
        self._dst_lbl.setStyleSheet("color: rgba(0,0,0,0.50); font-size: 10px;")
        self._dst_lbl.setWordWrap(True)
        btn_dst = QPushButton("Pick…")
        btn_dst.clicked.connect(self._pick_dest)
        dest_row.addWidget(self._dst_lbl, 1)
        dest_row.addWidget(btn_dst)
        self._dest_widget.setVisible(False)
        layout.addWidget(self._dest_widget)

        # ── Mode ──────────────────────────────────────────────────────────
        mode_row = QHBoxLayout()
        mode_row.addWidget(QLabel("Mode:"))
        self._mode_combo = QComboBox()
        self._mode_combo.addItems(["Daily", "Weekly", "Interval"])
        self._mode_combo.currentTextChanged.connect(self._on_mode_change)
        mode_row.addWidget(self._mode_combo)
        layout.addLayout(mode_row)

        # ── Time ──────────────────────────────────────────────────────────
        time_row = QHBoxLayout()
        time_row.addWidget(QLabel("Time:"))
        self._time_edit = QTimeEdit()
        self._time_edit.setDisplayFormat("HH:mm")
        time_row.addWidget(self._time_edit)
        layout.addLayout(time_row)

        # ── Day picker (Weekly only) ──────────────────────────────────────
        self._day_widget = QWidget()
        day_layout = QHBoxLayout(self._day_widget)
        day_layout.setContentsMargins(0, 0, 0, 0)
        self._day_checks: list[QCheckBox] = []
        for day in ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]:
            cb = QCheckBox(day)
            self._day_checks.append(cb)
            day_layout.addWidget(cb)
        layout.addWidget(self._day_widget)
        self._day_widget.hide()

        # ── Interval (Interval only) ──────────────────────────────────────
        self._interval_widget = QWidget()
        int_layout = QHBoxLayout(self._interval_widget)
        int_layout.setContentsMargins(0, 0, 0, 0)
        int_layout.addWidget(QLabel("Hours:"))
        self._interval_spin = QSpinBox()
        self._interval_spin.setRange(1, 168)
        self._interval_spin.setValue(1)
        int_layout.addWidget(self._interval_spin)
        layout.addWidget(self._interval_widget)
        self._interval_widget.hide()

        # ── Buttons row ───────────────────────────────────────────────────
        btn_row = QHBoxLayout()
        apply_btn = QPushButton("Save Schedule")
        apply_btn.clicked.connect(self._apply)
        btn_row.addWidget(apply_btn)

        run_now_btn = QPushButton("Run Now")
        run_now_btn.clicked.connect(self._run_now)
        btn_row.addWidget(run_now_btn)
        layout.addLayout(btn_row)

        # ── Next run / status ─────────────────────────────────────────────
        self._next_label = QLabel("Next Run: —")
        self._next_label.setStyleSheet("color: rgba(0,0,0,0.50); font-size: 10px;")
        layout.addWidget(self._next_label)

        self._status_lbl = QLabel("")
        self._status_lbl.setWordWrap(True)
        self._status_lbl.setStyleSheet("color: #15803d; font-size: 10px;")
        layout.addWidget(self._status_lbl)

        # ── Timer (60 s polling) ──────────────────────────────────────────
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._check_schedule)
        self._timer.start(60_000)

        self._load()

    # ── Helpers ────────────────────────────────────────────────────────────

    def _set_status(self, msg: str, error: bool = False) -> None:
        self._status_lbl.setText(msg)
        self._status_lbl.setStyleSheet(
            f"color: {'#dc2626' if error else '#15803d'}; font-size: 10px;"
        )
        if error:
            traceback.print_exc(file=sys.stderr)
            print(f"[{type(self).__name__}] {msg}", file=sys.stderr)

    def _on_workflow_change(self, name: str) -> None:
        self._dest_widget.setVisible(name == "Backup & Catalog")

    def _on_mode_change(self, mode: str) -> None:
        self._day_widget.setVisible(mode == "Weekly")
        self._interval_widget.setVisible(mode == "Interval")

    # ── Folder pickers ──────────────────────────────────────────────────────

    def _pick_source(self) -> None:
        from PyQt6.QtWidgets import QFileDialog
        folder = QFileDialog.getExistingDirectory(self, "Select source folder for scheduled run")
        if folder:
            self._source_folder = Path(folder)
            self._src_lbl.setText(str(self._source_folder))

    def _pick_dest(self) -> None:
        from PyQt6.QtWidgets import QFileDialog
        folder = QFileDialog.getExistingDirectory(self, "Select backup destination")
        if folder:
            self._backup_dest = Path(folder)
            self._dst_lbl.setText(str(self._backup_dest))

    # ── Persist settings ───────────────────────────────────────────────────

    def _load(self) -> None:
        data = _parse_kv(self._config.schedule_rules_file)
        self._enable_chk.setChecked(data.get("schedule_enabled", "false") == "true")

        wf = data.get("schedule_workflow", self._WORKFLOWS[0])
        idx = self._wf_combo.findText(wf)
        if idx >= 0:
            self._wf_combo.setCurrentIndex(idx)

        mode = data.get("schedule_mode", "Daily")
        idx = {"Daily": 0, "Weekly": 1, "Interval": 2}.get(mode, 0)
        self._mode_combo.setCurrentIndex(idx)

        t = data.get("schedule_time", "00:00")
        try:
            h, m = t.split(":")
            self._time_edit.setTime(QTime(int(h), int(m)))
        except Exception:
            pass

        src = data.get("schedule_source_folder", "")
        if src:
            self._source_folder = Path(src)
            self._src_lbl.setText(src)

        dst = data.get("schedule_backup_dest", "")
        if dst:
            self._backup_dest = Path(dst)
            self._dst_lbl.setText(dst)

        self._last_fired = data.get("schedule_last_fired", "")
        self._update_next_label()
        self._on_mode_change(self._mode_combo.currentText())
        self._on_workflow_change(self._wf_combo.currentText())

    def _apply(self) -> None:
        mode = self._mode_combo.currentText()
        time_str = self._time_edit.time().toString("HH:mm")
        days = ",".join(cb.text() for cb in self._day_checks if cb.isChecked())
        updates = {
            "schedule_enabled":          str(self._enable_chk.isChecked()).lower(),
            "schedule_workflow":         self._wf_combo.currentText(),
            "schedule_mode":             mode,
            "schedule_time":             time_str,
            "schedule_day":              days,
            "schedule_interval_hours":   str(self._interval_spin.value()),
            "schedule_source_folder":    str(self._source_folder or ""),
            "schedule_backup_dest":      str(self._backup_dest or ""),
            "schedule_last_fired":       self._last_fired,
        }
        _write_kv(self._config.schedule_rules_file, updates)
        _audit_log(self._config, "schedule_updated")
        self._set_status("Schedule saved.")
        self._update_next_label()

    def _update_next_label(self) -> None:
        if not self._enable_chk.isChecked():
            self._next_label.setText("Next Run: (disabled)")
            return
        mode = self._mode_combo.currentText()
        t = self._time_edit.time().toString("HH:mm")
        if mode == "Daily":
            self._next_label.setText(f"Next Run: daily at {t}")
        elif mode == "Weekly":
            days = [cb.text() for cb in self._day_checks if cb.isChecked()]
            self._next_label.setText(f"Next Run: weekly {', '.join(days) or '(no days)'} at {t}")
        else:
            h = self._interval_spin.value()
            self._next_label.setText(f"Next Run: every {h} hour(s)")

    # ── Schedule check (called every 60 s by QTimer) ───────────────────────

    def _check_schedule(self) -> None:
        if not self._enable_chk.isChecked():
            return
        if self._source_folder is None:
            return

        from datetime import datetime, timedelta
        now = datetime.now()
        mode = self._mode_combo.currentText()
        sched_time = self._time_edit.time()
        sched_hm = (sched_time.hour(), sched_time.minute())
        now_hm   = (now.hour, now.minute)

        due = False
        if mode == "Daily":
            due = now_hm == sched_hm and now.strftime("%Y-%m-%d") != self._last_fired[:10]
        elif mode == "Weekly":
            day_names = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
            today = day_names[now.weekday()]
            checked_days = [cb.text() for cb in self._day_checks if cb.isChecked()]
            due = (
                today in checked_days
                and now_hm == sched_hm
                and now.strftime("%Y-%m-%d") != self._last_fired[:10]
            )
        elif mode == "Interval":
            hours = self._interval_spin.value()
            if self._last_fired:
                try:
                    last = datetime.fromisoformat(self._last_fired)
                    due = now >= last + timedelta(hours=hours)
                except ValueError:
                    due = True
            else:
                due = True

        if due:
            self._fire()

    def _run_now(self) -> None:
        """Manual trigger — same code path as the scheduler."""
        if self._source_folder is None:
            self._set_status("Pick a source folder first.", error=True)
            return
        self._fire()

    def _fire(self) -> None:
        """Execute the selected workflow engine on the configured folder."""
        from datetime import datetime
        wf   = self._wf_combo.currentText()
        src  = self._source_folder
        cfg  = self._config

        self._set_status(f"Running '{wf}'…")
        from PyQt6.QtWidgets import QApplication
        QApplication.processEvents()

        try:
            if wf == "Sort Folder":
                from bsfc.folder_organizer import FolderOrganizer
                org = FolderOrganizer()
                scan = org.scan(src)
                result = org.organize(scan)
                org.catalog(scan, cfg.spreadsheet_index, source_label="scheduled_sort")
                self._set_status(
                    f"Sort done: {result.total_moved} moved, {result.total_skipped} skipped."
                )

            elif wf == "Clean Folder":
                from bsfc.clean_reviewer import CleanReviewer, send_to_trash
                proposal = CleanReviewer().scan(src)
                paths = [c.path for c in proposal.candidates]
                succeeded, errors = send_to_trash(paths)
                self._set_status(
                    f"Clean done: {len(succeeded)} trashed, {len(errors)} error(s)."
                )

            elif wf == "Find True Duplicates":
                from bsfc.hash_deduper import HashDeduper
                from bsfc.clean_reviewer import send_to_trash
                proposal = HashDeduper().scan(roots=[src])
                # Auto-trash all but oldest in each group
                to_trash = [p for g in proposal.groups for p in g.paths[1:]]
                succeeded, errors = send_to_trash(to_trash)
                self._set_status(
                    f"Dedup done: {len(succeeded)} dupes trashed, {len(errors)} error(s)."
                )

            elif wf == "Archive Stale Items":
                from bsfc.archive_proposer import ArchiveProposer
                proposal = ArchiveProposer().scan(src, threshold_days=365)
                proposer = ArchiveProposer()
                done, errs = 0, 0
                for c in proposal.candidates:
                    r = proposer.zip_item(c, cfg.cabinet_dir, cfg.spreadsheet_index)
                    if r.success:
                        done += 1
                    else:
                        errs += 1
                self._set_status(f"Archive done: {done} zipped, {errs} error(s).")

            elif wf == "Backup & Catalog":
                if self._backup_dest is None:
                    self._set_status("No backup destination set.", error=True)
                    return
                from bsfc.backup_cataloger import BackupCataloger
                cat_path = cfg.spreadsheet_index.parent / "backup_log.csv"
                result = BackupCataloger().backup(
                    source=src, dest=self._backup_dest,
                    incremental=True, catalog_path=cat_path,
                )
                self._set_status(
                    f"Backup done: {result.copied} copied, {result.skipped} skipped."
                )

        except Exception as exc:
            self._set_status(f"Error: {exc}", error=True)
            return

        # Record last fired time
        now_str = datetime.now().isoformat(timespec="seconds")
        self._last_fired = now_str
        data = _parse_kv(cfg.schedule_rules_file)
        data["schedule_last_fired"] = now_str
        _write_kv(cfg.schedule_rules_file, data)
        _audit_log(cfg, f"scheduled_{self._wf_combo.currentText().lower().replace(' ', '_')}")


# ---------------------------------------------------------------------------
# Section 4: StatusSummarySection
# ---------------------------------------------------------------------------

class StatusSummarySection(QGroupBox if _PYQT6_AVAILABLE else object):
    """Read-only status labels, auto-refreshed every 5 s. Per spec I-2."""

    def __init__(self, config: "BSFCConfig") -> None:
        if not _PYQT6_AVAILABLE:
            return
        super().__init__("Status Summary")
        self._config = config

        layout = QVBoxLayout(self)
        self._state_lbl = QLabel("Current State: —")
        self._sched_lbl = QLabel("Schedule Enabled: —")
        self._mode_lbl = QLabel("Schedule Mode: —")
        self._next_lbl = QLabel("Next Run: —")
        self._action_lbl = QLabel("Last Action: —")
        self._action_time_lbl = QLabel("Last Action Time: —")

        for lbl in [
            self._state_lbl, self._sched_lbl, self._mode_lbl,
            self._next_lbl, self._action_lbl, self._action_time_lbl,
        ]:
            layout.addWidget(lbl)

        self._refresh()
        timer = QTimer(self)
        timer.timeout.connect(self._refresh)
        timer.start(5000)

    def _refresh(self) -> None:
        state_data = _parse_kv(self._config.system_state_file)
        sched_data = _parse_kv(self._config.schedule_rules_file)
        self._state_lbl.setText(f"Current State: {state_data.get('state', '—')}")
        self._sched_lbl.setText(
            f"Schedule Enabled: {sched_data.get('schedule_enabled', '—')}"
        )
        self._mode_lbl.setText(f"Schedule Mode: {sched_data.get('schedule_mode', '—')}")
        self._next_lbl.setText(
            f"Next Run: {state_data.get('next_scheduled_run', '—')}"
        )

        # Read status file for last run info
        import json
        try:
            status_path = self._config.status_file_path
            if status_path.exists():
                info = json.loads(status_path.read_text(encoding="utf-8"))
                self._action_lbl.setText(
                    f"Last Action: processed={info.get('processed', 0)}"
                )
                self._action_time_lbl.setText(
                    f"Last Action Time: {info.get('last_run', '—')}"
                )
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Section 5: QuickAccessSection
# ---------------------------------------------------------------------------

class QuickAccessSection(QGroupBox if _PYQT6_AVAILABLE else object):
    """Buttons to open spreadsheet, library, quarantine, schemas. Per spec I-2."""

    def __init__(self, config: "BSFCConfig") -> None:
        if not _PYQT6_AVAILABLE:
            return
        super().__init__("Quick Access")
        self._config = config

        layout = QVBoxLayout(self)

        for label, path in [
            ("OPEN SPREADSHEET INDEX", config.spreadsheet_index),
            ("OPEN LIBRARY SCOPE", config.library_dir),
            ("OPEN QUARANTINE", config.quarantine_dir),
            ("OPEN METADATA SCHEMAS", config.json_schema_dir),
        ]:
            btn = QPushButton(label)
            p = path  # capture
            btn.clicked.connect(lambda checked=False, pp=p: self._open(pp))
            layout.addWidget(btn)

    def _open(self, path: Path) -> None:
        target = path if path.is_dir() else path.parent
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(target)))


# ---------------------------------------------------------------------------
# Fallback dummy
# ---------------------------------------------------------------------------

def _dummy_widget() -> object:
    class _Dummy:
        def show(self): pass
        def hide(self): pass
    return _Dummy()


# ---------------------------------------------------------------------------
# Section 6: CabinetToolsSection
# ---------------------------------------------------------------------------

class CabinetToolsSection(QGroupBox if _PYQT6_AVAILABLE else object):
    """
    Cabinet, duplicate review, category browser, ODS export, and vision
    auto-tagger — all in one section.  Added to the BSFC panel below the
    existing five sections.
    """

    def __init__(self, config: "BSFCConfig", parent=None) -> None:
        if not _PYQT6_AVAILABLE:
            return
        super().__init__("Cabinet & Organiser")
        self._config = config
        self._normalizer = None   # lazy-loaded
        self._cabinet    = None
        self._logger     = None

        layout = QVBoxLayout(self)
        layout.setSpacing(6)

        # ── Cabinet path display ──────────────────────────────────────────
        cab_row = QHBoxLayout()
        self._cab_lbl = QLabel()
        self._cab_lbl.setWordWrap(True)
        self._cab_lbl.setStyleSheet("color: rgba(0,0,0,0.50); font-size: 10px;")
        self._refresh_cabinet_label()
        cab_row.addWidget(self._cab_lbl, 1)

        open_cab_btn = QPushButton("Open")
        open_cab_btn.clicked.connect(self._open_cabinet)
        cab_row.addWidget(open_cab_btn)
        layout.addLayout(cab_row)

        # ── Search bar ───────────────────────────────────────────────────
        search_row = QHBoxLayout()
        self._search_box = __import__('PyQt6.QtWidgets', fromlist=['QLineEdit']).QLineEdit()
        self._search_box.setPlaceholderText("Search cabinet catalog… (name, tag, type)")
        self._search_box.returnPressed.connect(self._run_search)
        btn_search = QPushButton("Search")
        btn_search.setFixedWidth(68)
        btn_search.clicked.connect(self._run_search)
        search_row.addWidget(self._search_box, 1)
        search_row.addWidget(btn_search)
        layout.addLayout(search_row)

        # Compact results list (hidden until a search is run)
        self._search_results = QWidget()
        self._search_results_layout = QVBoxLayout(self._search_results)
        self._search_results_layout.setSpacing(1)
        self._search_results_layout.setContentsMargins(0, 0, 0, 0)
        from PyQt6.QtWidgets import QScrollArea
        self._search_scroll = QScrollArea()
        self._search_scroll.setWidgetResizable(True)
        self._search_scroll.setFixedHeight(130)
        self._search_scroll.setStyleSheet("QScrollArea { background: rgba(0,0,0,0.06); border: none; }")
        self._search_scroll.setWidget(self._search_results)
        self._search_scroll.setVisible(False)
        layout.addWidget(self._search_scroll)

        self._search_status = QLabel("")
        self._search_status.setStyleSheet("color: rgba(0,0,0,0.50); font-size: 10px;")
        self._search_status.setVisible(False)
        layout.addWidget(self._search_status)

        # ── Main action buttons ───────────────────────────────────────────
        btn_browser = QPushButton("📂  Browse Categories")
        btn_browser.clicked.connect(self._open_browser)
        layout.addWidget(btn_browser)

        btn_dupes = QPushButton("🔍  Review Duplicates")
        btn_dupes.clicked.connect(self._open_duplicate_review)
        layout.addWidget(btn_dupes)

        btn_ods = QPushButton("📊  Export ODS Spreadsheet")
        btn_ods.clicked.connect(self._export_ods)
        layout.addWidget(btn_ods)

        # ── Vision auto-tag row ───────────────────────────────────────────
        vision_row = QHBoxLayout()
        btn_vision = QPushButton("🤖  Vision Auto-Tag Images")
        btn_vision.clicked.connect(self._vision_tag)
        vision_row.addWidget(btn_vision)

        self._vision_status = QLabel("port 8082")
        self._vision_status.setStyleSheet("color: rgba(0,0,0,0.38); font-size: 10px;")
        vision_row.addWidget(self._vision_status)
        layout.addLayout(vision_row)

        self._status_lbl = QLabel("")
        self._status_lbl.setWordWrap(True)
        self._status_lbl.setStyleSheet("color: #15803d; font-size: 10px;")
        layout.addWidget(self._status_lbl)

    # ── Lazy init ──────────────────────────────────────────────────────────

    def _ensure_backends(self) -> bool:
        if self._normalizer is not None:
            return True
        try:
            from bsfc.logger import BSFCLogger
            from bsfc.metadata_normalizer import MetadataNormalizer
            from bsfc.cabinet_manager import CabinetManager
            self._logger     = BSFCLogger(self._config)
            self._normalizer = MetadataNormalizer(self._config, self._logger)
            self._cabinet    = CabinetManager(self._config, self._logger, self._normalizer)
            return True
        except Exception as exc:
            self._set_status(f"Init error: {exc}", error=True)
            return False

    # ── Helpers ────────────────────────────────────────────────────────────

    def _refresh_cabinet_label(self) -> None:
        cab = self._config.cabinet_dir
        self._cab_lbl.setText(f"Cabinet: {cab}")

    def _set_status(self, msg: str, error: bool = False) -> None:
        self._status_lbl.setText(msg)
        self._status_lbl.setStyleSheet(
            f"color: {'#dc2626' if error else '#15803d'}; font-size: 10px;"
        )
        if error:
            traceback.print_exc(file=sys.stderr)
            print(f"[{type(self).__name__}] {msg}", file=sys.stderr)

    def _open_cabinet(self) -> None:
        cab = self._config.cabinet_dir
        cab.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(cab)))

    def _run_search(self) -> None:
        query = self._search_box.text().strip().lower()
        if not query:
            return

        # Clear previous results
        while self._search_results_layout.count():
            item = self._search_results_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        csv_path = self._config.spreadsheet_index
        if not csv_path.exists():
            self._search_status.setText("Cabinet catalog not found — sort or index some files first.")
            self._search_status.setVisible(True)
            self._search_scroll.setVisible(False)
            return

        import csv as _csv
        matches: list[dict] = []
        try:
            with csv_path.open(newline="", encoding="utf-8") as fh:
                for row in _csv.DictReader(fh):
                    haystack = " ".join([
                        row.get("file_name", ""),
                        row.get("file_path", ""),
                        row.get("tags", ""),
                        row.get("file_type", ""),
                    ]).lower()
                    if query in haystack:
                        matches.append(row)
                        if len(matches) >= 50:  # cap results
                            break
        except Exception as exc:
            self._search_status.setText(f"Search error: {exc}")
            self._search_status.setVisible(True)
            return

        if not matches:
            self._search_status.setText(f"No results for \"{query}\"")
            self._search_status.setVisible(True)
            self._search_scroll.setVisible(False)
            return

        from PyQt6.QtWidgets import QHBoxLayout as _HBox, QLabel as _Lbl, QPushButton as _Btn, QWidget as _W
        for row in matches:
            fp = Path(row.get("file_path", ""))
            name = row.get("file_name") or fp.name
            ftype = row.get("file_type", "") or "?"
            tags = row.get("tags", "")

            row_w = _W()
            row_w.setStyleSheet("background: transparent;")
            row_l = _HBox(row_w)
            row_l.setContentsMargins(4, 1, 4, 1)
            row_l.setSpacing(6)

            text = f"{name}  [{ftype}]"
            if tags:
                text += f"  — {tags[:40]}"
            lbl = _Lbl(text)
            lbl.setStyleSheet("color: #374151; font-size: 10px;")
            lbl.setToolTip(str(fp))

            btn_reveal = _Btn("Reveal")
            btn_reveal.setFixedWidth(56)
            btn_reveal.setFixedHeight(20)
            btn_reveal.setStyleSheet("font-size: 10px; height: 20px; padding: 0 4px;")
            _path_capture = fp  # capture for lambda
            btn_reveal.clicked.connect(
                lambda _=None, p=_path_capture: QDesktopServices.openUrl(
                    QUrl.fromLocalFile(str(p.parent if p.parent.exists() else p))
                )
            )

            row_l.addWidget(lbl, 1)
            row_l.addWidget(btn_reveal)
            self._search_results_layout.addWidget(row_w)

        self._search_scroll.setVisible(True)
        cap_note = " (showing first 50)" if len(matches) == 50 else ""
        self._search_status.setText(f"{len(matches)} result(s) for \"{query}\"{cap_note}")
        self._search_status.setVisible(True)

    # ── Actions ────────────────────────────────────────────────────────────

    def _open_browser(self) -> None:
        if not self._ensure_backends():
            return
        from bsfc.gui.category_browser import CategoryBrowserDialog
        dlg = CategoryBrowserDialog(self._config, self._normalizer, parent=self)
        dlg.exec()

    def _open_duplicate_review(self) -> None:
        if not self._ensure_backends():
            return
        self._set_status("Scanning for duplicates…")
        try:
            from bsfc.duplicate_resolver import DuplicateResolver
            rows = self._normalizer.load_index()
            if not rows:
                self._set_status("No files indexed yet — run a scan first.")
                return
            resolver = DuplicateResolver(self._config, self._logger)
            groups = resolver.detect_duplicates(rows)
            if not groups:
                self._set_status("No duplicates found.")
                return
            self._set_status(f"Found {len(groups)} duplicate group(s). Opening review…")
            from bsfc.gui.duplicate_review import DuplicateReviewDialog
            dlg = DuplicateReviewDialog(
                groups, self._cabinet, self._normalizer, self._config, parent=self
            )
            dlg.exec()
            self._set_status("Duplicate review complete.")
        except Exception as exc:
            self._set_status(f"Error: {exc}", error=True)

    def _export_ods(self) -> None:
        if not self._ensure_backends():
            return
        self._set_status("Exporting ODS…")
        try:
            from bsfc.ods_exporter import export_ods
            out = export_ods(self._config)
            self._set_status(f"Saved: {out.name}")
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(out)))
        except ImportError:
            self._set_status("Install odfpy: pip install odfpy", error=True)
        except FileNotFoundError as exc:
            self._set_status(str(exc), error=True)
        except Exception as exc:
            self._set_status(f"Export error: {exc}", error=True)

    def _vision_tag(self) -> None:
        if not self._ensure_backends():
            return
        try:
            from bsfc.vision_tagger import VisionTagger, VisionTagError
        except ImportError as exc:
            self._set_status(str(exc), error=True)
            return

        tagger = VisionTagger()
        if not tagger.is_available():
            self._set_status(
                "Vision server not running. Start it in GGUF Chatbox → SERVER → Vision Server.",
                error=True,
            )
            return

        # Find untagged images in the index
        rows = self._normalizer.load_index()
        image_rows = [
            r for r in rows
            if (r.get("file_type") or "") == "image"
            and not r.get("tags", "")
            and Path(r.get("file_path", "")).is_file()
        ]

        if not image_rows:
            self._set_status("No untagged images found in index.")
            return

        self._set_status(f"Auto-tagging {len(image_rows)} image(s) via vision server…")

        tagged = 0
        errors = 0
        for row in image_rows:
            fp = Path(row["file_path"])
            try:
                meta = tagger.tag_image(fp)
                updates = {
                    "tags": ",".join(meta.get("tags", [])),
                    "processing_notes": meta.get("description", ""),
                    "last_action": "vision_auto_tag",
                    "last_action_timestamp": __import__("datetime").datetime.now().isoformat(timespec="seconds"),
                }
                # Merge subjects into processing_notes
                subj = meta.get("subjects", [])
                if subj:
                    updates["processing_notes"] = (
                        f"subjects: {', '.join(subj)}. " + updates["processing_notes"]
                    )
                self._normalizer.update_index(str(fp.resolve()), updates)
                tagged += 1
            except VisionTagError as exc:
                errors += 1
                self._logger.log_action("vision_tagger", "error", str(fp), str(exc))

        self._set_status(
            f"Vision tagging done: {tagged} tagged, {errors} error(s)."
            + (" Check logs for details." if errors else "")
        )


# ---------------------------------------------------------------------------
# Section 7: SortFolderSection
# ---------------------------------------------------------------------------

class SortFolderSection(QGroupBox if _PYQT6_AVAILABLE else object):
    """
    Primary SFC workflow: pick any folder → scan → preview → sort in place.

    Subfolders created as:
        <folder_name> audio/
        <folder_name> images/
        <folder_name> documents/  … etc.

    Every file seen (moved or not) is cataloged into the CSV index.
    Source-code folders trigger a warning before any files are moved.
    """

    def __init__(self, config: "BSFCConfig", parent=None) -> None:
        if not _PYQT6_AVAILABLE:
            return
        super().__init__("🗄  Sort Folder")
        self._config = config
        self._scan_result = None

        layout = QVBoxLayout(self)
        layout.setSpacing(6)

        # ── Folder picker ─────────────────────────────────────────────────
        pick_row = QHBoxLayout()
        self._folder_lbl = QLabel("No folder selected")
        self._folder_lbl.setWordWrap(True)
        self._folder_lbl.setStyleSheet("color: rgba(0,0,0,0.50); font-size: 10px;")
        pick_row.addWidget(self._folder_lbl, 1)

        btn_pick = QPushButton("Choose…")
        btn_pick.clicked.connect(self._pick_folder)
        pick_row.addWidget(btn_pick)
        layout.addLayout(pick_row)

        # ── Preview box ───────────────────────────────────────────────────
        from PyQt6.QtWidgets import QTextEdit
        self._preview = QTextEdit()
        self._preview.setReadOnly(True)
        self._preview.setFixedHeight(100)
        self._preview.setStyleSheet(
            "background: rgba(0,0,0,0.35); color: #e0e0e0; font-size: 10px; border: none;"
        )
        self._preview.setPlaceholderText("Scan preview will appear here…")
        layout.addWidget(self._preview)

        # ── Action buttons ────────────────────────────────────────────────
        btn_row = QHBoxLayout()

        self._btn_scan = QPushButton("Scan")
        self._btn_scan.setEnabled(False)
        self._btn_scan.clicked.connect(self._run_scan)
        btn_row.addWidget(self._btn_scan)

        self._btn_sort = QPushButton("Sort Now")
        self._btn_sort.setEnabled(False)
        self._btn_sort.clicked.connect(self._run_sort)
        btn_row.addWidget(self._btn_sort)

        self._btn_catalog = QPushButton("Catalog Only")
        self._btn_catalog.setEnabled(False)
        self._btn_catalog.setToolTip("Record all files in the index without moving anything.")
        self._btn_catalog.clicked.connect(self._run_catalog)
        btn_row.addWidget(self._btn_catalog)
        layout.addLayout(btn_row)

        # ── Status label ──────────────────────────────────────────────────
        self._status_lbl = QLabel("")
        self._status_lbl.setWordWrap(True)
        self._status_lbl.setStyleSheet("color: #15803d; font-size: 10px;")
        layout.addWidget(self._status_lbl)

    # ── Helpers ────────────────────────────────────────────────────────────

    def _set_status(self, msg: str, error: bool = False) -> None:
        self._status_lbl.setText(msg)
        self._status_lbl.setStyleSheet(
            f"color: {'#dc2626' if error else '#15803d'}; font-size: 10px;"
        )
        if error:
            traceback.print_exc(file=sys.stderr)
            print(f"[{type(self).__name__}] {msg}", file=sys.stderr)

    def _set_preview(self, lines: list) -> None:
        self._preview.setPlainText("\n".join(lines))

    # ── Actions ────────────────────────────────────────────────────────────

    def _pick_folder(self) -> None:
        from PyQt6.QtWidgets import QFileDialog
        folder = QFileDialog.getExistingDirectory(self, "Select folder to sort")
        if not folder:
            return
        self._selected_folder = Path(folder)
        self._folder_lbl.setText(str(self._selected_folder))
        self._scan_result = None
        self._btn_scan.setEnabled(True)
        self._btn_sort.setEnabled(False)
        self._btn_catalog.setEnabled(False)
        self._set_preview([])
        self._set_status("Folder selected. Click Scan to preview.")

    def _run_scan(self) -> None:
        from bsfc.folder_organizer import FolderOrganizer
        folder = getattr(self, "_selected_folder", None)
        if not folder:
            return
        self._set_status("Scanning…")
        try:
            organizer = FolderOrganizer()
            ignore_raw = getattr(self, "_ignore_edit", None)
            ignore_patterns = set()
            if ignore_raw:
                ignore_patterns = {
                    p.strip() for p in ignore_raw.text().split(",") if p.strip()
                }
            result = organizer.scan(folder, ignore_patterns=ignore_patterns)
            self._scan_result = result

            lines = result.preview_lines()
            if not lines:
                lines = ["(no sortable files found in folder root)"]
            if result.source_risk.detected:
                lines = ["⚠ SOURCE CODE DETECTED:", result.source_risk.summary(), ""] + lines

            self._set_preview(lines)
            self._btn_sort.setEnabled(result.has_files())
            self._btn_catalog.setEnabled(result.has_files())
            self._set_status(
                f"Scan complete: {result.total_files} file(s) in "
                f"{len(result.groups)} type group(s)."
                + (" ⚠ Source code risk — read preview!" if result.source_risk.detected else "")
            )
        except Exception as exc:
            self._set_status(f"Scan error: {exc}", error=True)

    def _run_sort(self) -> None:
        if not self._scan_result:
            return

        if self._scan_result.source_risk.detected:
            from PyQt6.QtWidgets import QMessageBox
            msg = QMessageBox(self)
            msg.setWindowTitle("⚠ Source Code Detected")
            msg.setIcon(QMessageBox.Icon.Warning)
            msg.setText(
                "This folder contains app source code that should not be separated.\n"
                "Moving files may break the application.\n\n"
                "Detected signatures:\n" + self._scan_result.source_risk.summary()
            )
            msg.setInformativeText("Do you wish to proceed with sorting anyway?")
            msg.setStandardButtons(
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel
            )
            msg.setDefaultButton(QMessageBox.StandardButton.Cancel)
            if msg.exec() != QMessageBox.StandardButton.Yes:
                self._set_status("Sort cancelled.")
                return

        self._set_status("Sorting…")
        self._btn_sort.setEnabled(False)
        try:
            from bsfc.folder_organizer import FolderOrganizer
            organizer = FolderOrganizer()

            log_lines: list = []
            result = organizer.organize(
                self._scan_result,
                on_progress=lambda m: log_lines.append(m),
            )

            csv_path = self._config.spreadsheet_index
            organizer.catalog(self._scan_result, csv_path, source_label="sort_folder")

            summary = [f"✓ Sorted {result.total_moved} file(s)."] + [
                f"  {l}" for l in log_lines[-10:]
            ]
            if result.collisions:
                c0 = result.collisions[0]
                summary.append(
                    f"  ↪ {len(result.collisions)} name conflict(s) auto-renamed "
                    f"(e.g. {c0[0]} → {c0[1]})."
                )
            if result.total_skipped:
                summary.append(f"  ⚠ {result.total_skipped} skipped — check permissions.")
            self._set_preview(summary)
            collision_note = f", {len(result.collisions)} renamed" if result.collisions else ""
            self._set_status(f"Done. {result.total_moved} moved{collision_note}, {result.total_skipped} skipped.")
            self._scan_result = None
            self._btn_sort.setEnabled(False)
            self._btn_catalog.setEnabled(False)
        except Exception as exc:
            self._set_status(f"Sort error: {exc}", error=True)
            self._btn_sort.setEnabled(True)

    def _run_catalog(self) -> None:
        if not self._scan_result:
            return
        self._set_status("Cataloging…")
        try:
            from bsfc.folder_organizer import FolderOrganizer
            organizer = FolderOrganizer()
            csv_path = self._config.spreadsheet_index
            written = organizer.catalog(self._scan_result, csv_path, source_label="catalog_scan")
            self._set_status(
                f"Cataloged {written} new file(s) into {csv_path.name}"
                if written else "All files already in catalog."
            )
        except Exception as exc:
            self._set_status(f"Catalog error: {exc}", error=True)


# ---------------------------------------------------------------------------
# Section 8: CleanFolderSection
# ---------------------------------------------------------------------------

class CleanFolderSection(QGroupBox if _PYQT6_AVAILABLE else object):
    """
    Clean workflow: scan a folder, propose files for recycle bin grouped by
    reason, let user tick/untick items, then send approved items to trash.
    """

    def __init__(self, config: "BSFCConfig", parent=None) -> None:
        if not _PYQT6_AVAILABLE:
            return
        super().__init__("🧹  Clean Folder")
        self._config = config
        self._proposal = None
        self._checkboxes = []

        layout = QVBoxLayout(self)
        layout.setSpacing(6)

        pick_row = QHBoxLayout()
        self._folder_lbl = QLabel("No folder selected")
        self._folder_lbl.setWordWrap(True)
        self._folder_lbl.setStyleSheet("color: rgba(0,0,0,0.50); font-size: 10px;")
        pick_row.addWidget(self._folder_lbl, 1)
        btn_pick = QPushButton("Choose...")
        btn_pick.clicked.connect(self._pick_folder)
        pick_row.addWidget(btn_pick)
        layout.addLayout(pick_row)

        self._btn_scan = QPushButton("Scan for Junk")
        self._btn_scan.setEnabled(False)
        self._btn_scan.clicked.connect(self._run_scan)
        layout.addWidget(self._btn_scan)

        from PyQt6.QtWidgets import QScrollArea
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFixedHeight(180)
        scroll.setStyleSheet("QScrollArea { background: rgba(0,0,0,0.06); border: none; }")
        self._list_widget = QWidget()
        self._list_layout = QVBoxLayout(self._list_widget)
        self._list_layout.setSpacing(2)
        self._list_layout.setContentsMargins(4, 4, 4, 4)
        scroll.setWidget(self._list_widget)
        layout.addWidget(scroll)

        sel_row = QHBoxLayout()
        btn_all = QPushButton("Select All")
        btn_all.clicked.connect(self._select_all)
        btn_none = QPushButton("Select None")
        btn_none.clicked.connect(self._select_none)
        sel_row.addWidget(btn_all)
        sel_row.addWidget(btn_none)
        layout.addLayout(sel_row)

        self._summary_lbl = QLabel("")
        self._summary_lbl.setStyleSheet("color: rgba(0,0,0,0.50); font-size: 10px;")
        layout.addWidget(self._summary_lbl)

        self._btn_trash = QPushButton("Send Selected to Recycle Bin")
        self._btn_trash.setEnabled(False)
        self._btn_trash.setStyleSheet(
            "QPushButton { color: #dc2626; border-color: rgba(220,38,38,0.4); }"
            "QPushButton:hover { background: rgba(220,38,38,0.12); }"
        )
        self._btn_trash.clicked.connect(self._run_trash)
        layout.addWidget(self._btn_trash)

        self._status_lbl = QLabel("")
        self._status_lbl.setWordWrap(True)
        self._status_lbl.setStyleSheet("color: #15803d; font-size: 10px;")
        layout.addWidget(self._status_lbl)

    def _set_status(self, msg: str, error: bool = False) -> None:
        self._status_lbl.setText(msg)
        self._status_lbl.setStyleSheet(
            f"color: {'#dc2626' if error else '#15803d'}; font-size: 10px;"
        )
        if error:
            traceback.print_exc(file=sys.stderr)
            print(f"[{type(self).__name__}] {msg}", file=sys.stderr)

    def _clear_list(self) -> None:
        self._checkboxes.clear()
        while self._list_layout.count():
            item = self._list_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

    def _select_all(self) -> None:
        for cb, _ in self._checkboxes:
            cb.setChecked(True)
        self._update_summary()

    def _select_none(self) -> None:
        for cb, _ in self._checkboxes:
            cb.setChecked(False)
        self._update_summary()

    def _update_summary(self) -> None:
        selected = [c for cb, c in self._checkboxes if cb.isChecked()]
        b = sum(c.size_bytes for c in selected)
        size_str = (
            f"{b} B" if b < 1024 else
            f"{b / 1024:.1f} KB" if b < 1024 ** 2 else
            f"{b / 1024 ** 2:.1f} MB"
        )
        self._summary_lbl.setText(f"{len(selected)} selected  |  {size_str} will be freed")
        self._btn_trash.setEnabled(bool(selected))

    def _pick_folder(self) -> None:
        from PyQt6.QtWidgets import QFileDialog
        folder = QFileDialog.getExistingDirectory(self, "Select folder to clean")
        if not folder:
            return
        self._selected_folder = Path(folder)
        self._folder_lbl.setText(str(self._selected_folder))
        self._proposal = None
        self._clear_list()
        self._btn_scan.setEnabled(True)
        self._btn_trash.setEnabled(False)
        self._summary_lbl.setText("")
        self._set_status("Folder selected. Click 'Scan for Junk'.")

    def _run_scan(self) -> None:
        folder = getattr(self, "_selected_folder", None)
        if not folder:
            return
        self._set_status("Scanning...")
        self._clear_list()
        try:
            from bsfc.clean_reviewer import CleanReviewer, CATEGORY_LABELS
            from PyQt6.QtWidgets import QLabel as _QL, QCheckBox as _QCB, QHBoxLayout as _QHB, QWidget as _QW
            reviewer = CleanReviewer()
            proposal = self._proposal = reviewer.scan(folder)

            if not proposal.has_candidates():
                self._set_status("No junk found — folder looks clean!")
                self._summary_lbl.setText("")
                return

            for category, candidates in proposal.groups.items():
                group_label = CATEGORY_LABELS.get(category, category)
                hdr = _QL(f"-- {group_label} ({len(candidates)}) --")
                hdr.setStyleSheet("color: #b45309; font-size: 10px; font-weight: bold; padding: 4px 0 2px 0;")
                self._list_layout.addWidget(hdr)
                for c in candidates:
                    row_w = _QW()
                    row_w.setStyleSheet("background: transparent;")
                    row_h = _QHB(row_w)
                    row_h.setContentsMargins(0, 0, 0, 0)
                    row_h.setSpacing(4)
                    cb = _QCB()
                    cb.setChecked(True)
                    cb.stateChanged.connect(lambda _: self._update_summary())
                    row_h.addWidget(cb)
                    lbl = _QL(f"{c.path.name}  [{c.size_str}]  -- {c.reason}")
                    lbl.setStyleSheet("color: #374151; font-size: 10px;")
                    lbl.setWordWrap(True)
                    row_h.addWidget(lbl, 1)
                    self._list_layout.addWidget(row_w)
                    self._checkboxes.append((cb, c))

            self._list_layout.addStretch()
            self._update_summary()
            self._set_status(f"Found {proposal.total} item(s)  |  {proposal.size_str()} total.")
        except Exception as exc:
            self._set_status(f"Scan error: {exc}", error=True)

    def _run_trash(self) -> None:
        selected = [c for cb, c in self._checkboxes if cb.isChecked()]
        if not selected:
            return
        from PyQt6.QtWidgets import QMessageBox
        msg = QMessageBox(self)
        msg.setWindowTitle("Send to Recycle Bin?")
        msg.setIcon(QMessageBox.Icon.Question)
        msg.setText(
            f"Send {len(selected)} file(s) to the Recycle Bin?\n\nYou can restore them if needed."
        )
        msg.setDetailedText("\n".join(f"  - {c.path.name}" for c in selected[:15]))
        msg.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel)
        msg.setDefaultButton(QMessageBox.StandardButton.Cancel)
        if msg.exec() != QMessageBox.StandardButton.Yes:
            self._set_status("Cancelled.")
            return
        self._btn_trash.setEnabled(False)
        self._set_status("Sending to Recycle Bin...")
        try:
            from bsfc.clean_reviewer import send_to_trash
            succeeded, failed = send_to_trash([c.path for c in selected])
            survivors = []
            for cb, c in self._checkboxes:
                if c.path in succeeded:
                    cb.parent().setVisible(False)
                else:
                    survivors.append((cb, c))
            self._checkboxes = survivors
            self._update_summary()
            msg2 = [f"Sent {len(succeeded)} file(s) to Recycle Bin."]
            if failed:
                msg2.append(f"{len(failed)} failed.")
            self._set_status(" ".join(msg2), error=bool(failed))
        except ImportError as exc:
            self._set_status(str(exc), error=True)
        except Exception as exc:
            self._set_status(f"Error: {exc}", error=True)
            self._btn_trash.setEnabled(True)


# ---------------------------------------------------------------------------
# Section 9: ArchiveFolderSection
# ---------------------------------------------------------------------------

class ArchiveFolderSection(QGroupBox if _PYQT6_AVAILABLE else object):
    """
    Archive workflow: scan a folder for stale items (files + subfolders),
    group them by age, let user select which to zip into the cabinet archive.
    Original files are NOT deleted — they are zipped into:
        ~/Desktop/file cabinet/archive/YYYY-MM/<name>.zip
    and a catalog entry is written.
    """

    def __init__(self, config: "BSFCConfig", parent=None) -> None:
        if not _PYQT6_AVAILABLE:
            return
        super().__init__("🤐  Archive Stale Items")
        self._config = config
        self._proposal = None
        self._checkboxes = []

        layout = QVBoxLayout(self)
        layout.setSpacing(6)

        # ── Folder picker ─────────────────────────────────────────────────
        pick_row = QHBoxLayout()
        self._folder_lbl = QLabel("No folder selected")
        self._folder_lbl.setWordWrap(True)
        self._folder_lbl.setStyleSheet("color: rgba(0,0,0,0.50); font-size: 10px;")
        pick_row.addWidget(self._folder_lbl, 1)
        btn_pick = QPushButton("Choose...")
        btn_pick.clicked.connect(self._pick_folder)
        pick_row.addWidget(btn_pick)
        layout.addLayout(pick_row)

        # ── Threshold picker ──────────────────────────────────────────────
        thresh_row = QHBoxLayout()
        thresh_row.addWidget(QLabel("Not used in:"))
        self._threshold_combo = QComboBox()
        from bsfc.archive_proposer import THRESHOLD_OPTIONS
        for label in THRESHOLD_OPTIONS:
            self._threshold_combo.addItem(label)
        self._threshold_combo.setCurrentIndex(2)  # default: 1 year
        thresh_row.addWidget(self._threshold_combo)
        thresh_row.addStretch()
        layout.addLayout(thresh_row)

        # ── Scan button ───────────────────────────────────────────────────
        self._btn_scan = QPushButton("Scan for Stale Items")
        self._btn_scan.setEnabled(False)
        self._btn_scan.clicked.connect(self._run_scan)
        layout.addWidget(self._btn_scan)

        # ── Scrollable checklist ──────────────────────────────────────────
        from PyQt6.QtWidgets import QScrollArea
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFixedHeight(190)
        scroll.setStyleSheet("QScrollArea { background: rgba(0,0,0,0.06); border: none; }")
        self._list_widget = QWidget()
        self._list_layout = QVBoxLayout(self._list_widget)
        self._list_layout.setSpacing(2)
        self._list_layout.setContentsMargins(4, 4, 4, 4)
        scroll.setWidget(self._list_widget)
        layout.addWidget(scroll)

        # ── Select all / none ─────────────────────────────────────────────
        sel_row = QHBoxLayout()
        btn_all = QPushButton("Select All")
        btn_all.clicked.connect(self._select_all)
        btn_none = QPushButton("Select None")
        btn_none.clicked.connect(self._select_none)
        sel_row.addWidget(btn_all)
        sel_row.addWidget(btn_none)
        layout.addLayout(sel_row)

        # ── Summary + archive button ──────────────────────────────────────
        self._summary_lbl = QLabel("")
        self._summary_lbl.setStyleSheet("color: rgba(0,0,0,0.50); font-size: 10px;")
        layout.addWidget(self._summary_lbl)

        self._btn_archive = QPushButton("Zip & Archive Selected")
        self._btn_archive.setEnabled(False)
        self._btn_archive.clicked.connect(self._run_archive)
        layout.addWidget(self._btn_archive)

        self._status_lbl = QLabel("")
        self._status_lbl.setWordWrap(True)
        self._status_lbl.setStyleSheet("color: #15803d; font-size: 10px;")
        layout.addWidget(self._status_lbl)

    def _set_status(self, msg: str, error: bool = False) -> None:
        self._status_lbl.setText(msg)
        self._status_lbl.setStyleSheet(
            f"color: {'#dc2626' if error else '#15803d'}; font-size: 10px;"
        )
        if error:
            traceback.print_exc(file=sys.stderr)
            print(f"[{type(self).__name__}] {msg}", file=sys.stderr)

    def _clear_list(self) -> None:
        self._checkboxes.clear()
        while self._list_layout.count():
            item = self._list_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

    def _select_all(self) -> None:
        for cb, _ in self._checkboxes:
            cb.setChecked(True)
        self._update_summary()

    def _select_none(self) -> None:
        for cb, _ in self._checkboxes:
            cb.setChecked(False)
        self._update_summary()

    def _update_summary(self) -> None:
        selected = [c for cb, c in self._checkboxes if cb.isChecked()]
        b = sum(c.size_bytes for c in selected)
        size_str = (
            f"{b / 1024:.1f} KB" if b < 1024 ** 2 else
            f"{b / 1024 ** 2:.1f} MB" if b < 1024 ** 3 else
            f"{b / 1024 ** 3:.1f} GB"
        )
        self._summary_lbl.setText(f"{len(selected)} selected  |  {size_str} to zip")
        self._btn_archive.setEnabled(bool(selected))

    def _pick_folder(self) -> None:
        from PyQt6.QtWidgets import QFileDialog
        folder = QFileDialog.getExistingDirectory(self, "Select folder to scan for stale items")
        if not folder:
            return
        self._selected_folder = Path(folder)
        self._folder_lbl.setText(str(self._selected_folder))
        self._proposal = None
        self._clear_list()
        self._btn_scan.setEnabled(True)
        self._btn_archive.setEnabled(False)
        self._summary_lbl.setText("")
        self._set_status("Folder selected. Click 'Scan for Stale Items'.")

    def _run_scan(self) -> None:
        folder = getattr(self, "_selected_folder", None)
        if not folder:
            return
        from bsfc.archive_proposer import ArchiveProposer, THRESHOLD_OPTIONS
        thresh_label = self._threshold_combo.currentText()
        thresh_days = THRESHOLD_OPTIONS.get(thresh_label, 365)
        self._set_status(f"Scanning for items not used in {thresh_label}...")
        self._clear_list()
        try:
            from PyQt6.QtWidgets import QLabel as _QL, QCheckBox as _QCB, QHBoxLayout as _QHB, QWidget as _QW
            proposer = ArchiveProposer()
            proposal = self._proposal = proposer.scan(folder, thresh_days)

            if not proposal.has_candidates():
                self._set_status(f"No stale items found (threshold: {thresh_label}).")
                self._summary_lbl.setText("")
                return

            for bracket, candidates in proposal.groups.items():
                hdr = _QL(f"-- {bracket} ({len(candidates)}) --")
                hdr.setStyleSheet("color: #c2410c; font-size: 10px; font-weight: bold; padding: 4px 0 2px 0;")
                self._list_layout.addWidget(hdr)
                for c in candidates:
                    row_w = _QW()
                    row_w.setStyleSheet("background: transparent;")
                    row_h = _QHB(row_w)
                    row_h.setContentsMargins(0, 0, 0, 0)
                    row_h.setSpacing(4)
                    cb = _QCB()
                    cb.setChecked(True)
                    cb.stateChanged.connect(lambda _: self._update_summary())
                    row_h.addWidget(cb)
                    icon = c.type_icon
                    lbl = _QL(f"{icon} {c.path.name}  [{c.size_str}]  -- last used {c.last_touched_str}")
                    lbl.setStyleSheet("color: #374151; font-size: 10px;")
                    lbl.setWordWrap(True)
                    row_h.addWidget(lbl, 1)
                    self._list_layout.addWidget(row_w)
                    self._checkboxes.append((cb, c))

            self._list_layout.addStretch()
            self._update_summary()
            self._set_status(
                f"Found {proposal.total} stale item(s)  |  {proposal.size_str()} total."
            )
        except Exception as exc:
            self._set_status(f"Scan error: {exc}", error=True)

    def _run_archive(self) -> None:
        selected = [c for cb, c in self._checkboxes if cb.isChecked()]
        if not selected:
            return
        from PyQt6.QtWidgets import QMessageBox
        msg = QMessageBox(self)
        msg.setWindowTitle("Zip & Archive?")
        msg.setIcon(QMessageBox.Icon.Question)
        cab = self._config.cabinet_dir
        msg.setText(
            f"Zip {len(selected)} item(s) to:\n{cab}/archive/YYYY-MM/\n\n"
            "Original files will NOT be deleted."
        )
        msg.setDetailedText("\n".join(f"  - {c.path.name}" for c in selected[:15]))
        msg.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel)
        msg.setDefaultButton(QMessageBox.StandardButton.Yes)
        if msg.exec() != QMessageBox.StandardButton.Yes:
            self._set_status("Cancelled.")
            return

        self._btn_archive.setEnabled(False)
        self._set_status(f"Archiving {len(selected)} item(s)...")
        try:
            from bsfc.archive_proposer import ArchiveProposer
            proposer = ArchiveProposer()
            cabinet_dir = self._config.cabinet_dir
            csv_path = self._config.spreadsheet_index

            done = 0
            errors = []
            for c in selected:
                result = proposer.zip_item(c, cabinet_dir, csv_path)
                if result.success:
                    done += 1
                    # Hide row in list
                    for cb2, c2 in self._checkboxes:
                        if c2.path == c.path:
                            cb2.parent().setVisible(False)
                else:
                    errors.append(f"{c.path.name}: {result.error}")

            self._checkboxes = [(cb, c) for cb, c in self._checkboxes if cb.parent().isVisible()]
            self._update_summary()

            if errors:
                self._set_status(
                    f"Archived {done}, {len(errors)} error(s): {errors[0]}", error=True
                )
            else:
                self._set_status(
                    f"Done. {done} item(s) zipped to {cabinet_dir.name}/archive/"
                )
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(cabinet_dir / "archive")))
        except Exception as exc:
            self._set_status(f"Archive error: {exc}", error=True)
            self._btn_archive.setEnabled(True)


# ---------------------------------------------------------------------------
# Section 10: BackupCatalogSection
# ---------------------------------------------------------------------------
class BackupCatalogSection(QGroupBox if _PYQT6_AVAILABLE else object):
    """Workflow 4 — copy a folder to an external drive and catalog every file."""

    def __init__(self, config: "BSFCConfig") -> None:
        if not _PYQT6_AVAILABLE:
            return
        super().__init__("💾  Backup & Catalog")
        self._config = config
        self._source: Path | None = None
        self._dest: Path | None = None

        root = QVBoxLayout(self)
        root.setSpacing(6)

        # --- Source row ---
        row_src = QHBoxLayout()
        self._lbl_src = QLabel("Source folder: (none)")
        self._lbl_src.setWordWrap(True)
        self._lbl_src.setStyleSheet("color: rgba(0,0,0,0.50); font-size: 11px;")
        btn_src = QPushButton("Pick Source…")
        btn_src.setFixedWidth(120)
        btn_src.clicked.connect(self._pick_source)
        row_src.addWidget(self._lbl_src, 1)
        row_src.addWidget(btn_src)
        root.addLayout(row_src)

        # --- Destination row ---
        row_dst = QHBoxLayout()
        self._lbl_dst = QLabel("Destination: (none)")
        self._lbl_dst.setWordWrap(True)
        self._lbl_dst.setStyleSheet("color: rgba(0,0,0,0.50); font-size: 11px;")
        btn_dst = QPushButton("Pick Destination…")
        btn_dst.setFixedWidth(120)
        btn_dst.clicked.connect(self._pick_dest)
        row_dst.addWidget(self._lbl_dst, 1)
        row_dst.addWidget(btn_dst)
        root.addLayout(row_dst)

        # --- Options ---
        self._chk_incremental = QCheckBox("Incremental — skip unchanged files (same size + date)")
        self._chk_incremental.setChecked(True)
        root.addWidget(self._chk_incremental)

        # --- Backup button ---
        self._btn_backup = QPushButton("Backup & Catalog")
        self._btn_backup.setStyleSheet(
            "QPushButton { background: rgba(0,120,212,0.12); border: 1px solid #0078d4; }"
            "QPushButton:hover { background: rgba(0,120,212,0.22); }"
            "QPushButton:disabled { opacity: 0.4; }"
        )
        self._btn_backup.clicked.connect(self._run_backup)
        root.addWidget(self._btn_backup)

        # --- Progress label ---
        self._lbl_progress = QLabel("")
        self._lbl_progress.setStyleSheet("color: rgba(0,0,0,0.55); font-size: 11px;")
        root.addWidget(self._lbl_progress)

        # --- Status label ---
        self._lbl_status = QLabel("")
        self._lbl_status.setWordWrap(True)
        self._lbl_status.setStyleSheet("color: rgba(0,0,0,0.50); font-size: 11px;")
        root.addWidget(self._lbl_status)

    # ------------------------------------------------------------------
    # Folder pickers
    # ------------------------------------------------------------------
    def _pick_source(self) -> None:
        from PyQt6.QtWidgets import QFileDialog
        folder = QFileDialog.getExistingDirectory(self, "Select Source Folder")
        if folder:
            self._source = Path(folder)
            self._lbl_src.setText(f"Source: {folder}")
            self._lbl_status.setText("")

    def _pick_dest(self) -> None:
        from PyQt6.QtWidgets import QFileDialog
        folder = QFileDialog.getExistingDirectory(self, "Select Backup Destination")
        if folder:
            self._dest = Path(folder)
            self._lbl_dst.setText(f"Destination: {folder}")
            self._lbl_status.setText("")

    # ------------------------------------------------------------------
    # Status helpers
    # ------------------------------------------------------------------
    def _set_status(self, msg: str, *, error: bool = False) -> None:
        color = "#dc2626" if error else "rgba(0,0,0,0.55)"
        self._lbl_status.setStyleSheet(f"color: {color}; font-size: 11px;")
        self._lbl_status.setText(msg)

    # ------------------------------------------------------------------
    # Backup
    # ------------------------------------------------------------------
    def _run_backup(self) -> None:
        if self._source is None or not self._source.is_dir():
            self._set_status("Pick a valid source folder first.", error=True)
            return
        if self._dest is None or not self._dest.is_dir():
            self._set_status("Pick a valid destination folder first.", error=True)
            return
        if self._dest == self._source or self._source in self._dest.parents:
            self._set_status("Destination must be outside the source folder.", error=True)
            return

        # Estimate file count for user confirmation
        try:
            from bsfc.backup_cataloger import BackupCataloger
            cataloger = BackupCataloger()
            all_files = cataloger.walk_files(self._source)
        except Exception as exc:
            self._set_status(f"Scan error: {exc}", error=True)
            return

        total_files = len(all_files)
        incremental = self._chk_incremental.isChecked()
        inc_note = " (incremental — unchanged files will be skipped)" if incremental else ""

        msg_box = __import__("PyQt6.QtWidgets", fromlist=["QMessageBox"]).QMessageBox(self)
        msg_box.setWindowTitle("Confirm Backup")
        msg_box.setText(
            f"Back up <b>{self._source.name}</b> → <b>{self._dest}</b>?<br>"
            f"{total_files} file(s) found{inc_note}."
        )
        msg_box.setStandardButtons(
            __import__("PyQt6.QtWidgets", fromlist=["QMessageBox"]).QMessageBox.StandardButton.Yes
            | __import__("PyQt6.QtWidgets", fromlist=["QMessageBox"]).QMessageBox.StandardButton.Cancel
        )
        msg_box.setDefaultButton(
            __import__("PyQt6.QtWidgets", fromlist=["QMessageBox"]).QMessageBox.StandardButton.Yes
        )
        if msg_box.exec() != __import__("PyQt6.QtWidgets", fromlist=["QMessageBox"]).QMessageBox.StandardButton.Yes:
            self._set_status("Cancelled.")
            return

        self._btn_backup.setEnabled(False)
        self._lbl_progress.setText(f"0 / {total_files} files")
        self._set_status("Backing up…")

        try:
            catalog_path = self._config.spreadsheet_index.parent / "backup_log.csv"

            def _on_progress(done: int, total: int, rec) -> None:
                self._lbl_progress.setText(f"{done} / {total} files  —  {rec.status}: {rec.source.name}")
                # Process Qt events to keep UI responsive
                from PyQt6.QtWidgets import QApplication
                QApplication.processEvents()

            result = cataloger.backup(
                source=self._source,
                dest=self._dest,
                incremental=incremental,
                catalog_path=catalog_path,
                on_progress=_on_progress,
            )

            self._lbl_progress.setText(f"{result.total} files processed")
            summary = f"Done — {result.copied} copied, {result.skipped} skipped"
            if result.errors:
                summary += f", {result.errors} error(s)"
            if result.catalog_path:
                summary += f" | Catalog: {result.catalog_path.name}"
            self._set_status(summary, error=bool(result.errors))

            # Open destination in Explorer
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._dest / self._source.name)))

        except Exception as exc:
            self._set_status(f"Backup error: {exc}", error=True)
        finally:
            self._btn_backup.setEnabled(True)


# ---------------------------------------------------------------------------
# Section 11: DuplicateHashSection
# ---------------------------------------------------------------------------
class DuplicateHashSection(QGroupBox if _PYQT6_AVAILABLE else object):
    """Workflow 5 — find byte-for-byte duplicate files using SHA-256 hashing."""

    def __init__(self, config: "BSFCConfig") -> None:
        if not _PYQT6_AVAILABLE:
            return
        super().__init__("🔎  Find True Duplicates")
        self._config = config
        self._root: Path | None = None
        self._checkboxes: list[tuple["QCheckBox", Path]] = []

        layout = QVBoxLayout(self)
        layout.setSpacing(6)

        # --- Folder picker ---
        pick_row = QHBoxLayout()
        self._folder_lbl = QLabel("Folder: (none)")
        self._folder_lbl.setWordWrap(True)
        self._folder_lbl.setStyleSheet("color: rgba(0,0,0,0.50); font-size: 10px;")
        btn_pick = QPushButton("Pick Folder…")
        btn_pick.setFixedWidth(110)
        btn_pick.clicked.connect(self._pick_folder)
        pick_row.addWidget(self._folder_lbl, 1)
        pick_row.addWidget(btn_pick)
        layout.addLayout(pick_row)

        # --- Options row ---
        self._chk_recursive = QCheckBox("Include subfolders")
        self._chk_recursive.setChecked(True)
        layout.addWidget(self._chk_recursive)

        # --- Scan button ---
        self._btn_scan = QPushButton("Scan for Duplicates")
        self._btn_scan.clicked.connect(self._run_scan)
        layout.addWidget(self._btn_scan)

        # --- Scroll list ---
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFixedHeight(200)
        scroll.setStyleSheet("QScrollArea { background: rgba(0,0,0,0.06); border: none; }")
        self._list_widget = QWidget()
        self._list_layout = QVBoxLayout(self._list_widget)
        self._list_layout.setSpacing(2)
        self._list_layout.setContentsMargins(4, 4, 4, 4)
        scroll.setWidget(self._list_widget)
        layout.addWidget(scroll)

        # --- Select All / None ---
        sel_row = QHBoxLayout()
        btn_all = QPushButton("Select All Copies")
        btn_all.clicked.connect(self._select_all)
        btn_none = QPushButton("Select None")
        btn_none.clicked.connect(self._select_none)
        sel_row.addWidget(btn_all)
        sel_row.addWidget(btn_none)
        layout.addLayout(sel_row)

        # --- Summary ---
        self._summary_lbl = QLabel("")
        self._summary_lbl.setStyleSheet("color: rgba(0,0,0,0.50); font-size: 10px;")
        layout.addWidget(self._summary_lbl)

        # --- Delete button ---
        self._btn_trash = QPushButton("Send Selected to Recycle Bin")
        self._btn_trash.setEnabled(False)
        self._btn_trash.setStyleSheet(
            "QPushButton { color: #dc2626; border-color: rgba(220,38,38,0.4); }"
            "QPushButton:hover { background: rgba(220,38,38,0.12); }"
        )
        self._btn_trash.clicked.connect(self._run_trash)
        layout.addWidget(self._btn_trash)

        # --- Status ---
        self._status_lbl = QLabel("")
        self._status_lbl.setWordWrap(True)
        self._status_lbl.setStyleSheet("color: #15803d; font-size: 10px;")
        layout.addWidget(self._status_lbl)

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    def _set_status(self, msg: str, error: bool = False) -> None:
        self._status_lbl.setText(msg)
        self._status_lbl.setStyleSheet(
            f"color: {'#dc2626' if error else '#15803d'}; font-size: 10px;"
        )
        if error:
            traceback.print_exc(file=sys.stderr)
            print(f"[{type(self).__name__}] {msg}", file=sys.stderr)

    def _clear_list(self) -> None:
        self._checkboxes.clear()
        while self._list_layout.count():
            item = self._list_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

    def _update_summary(self) -> None:
        visible = [(cb, p) for cb, p in self._checkboxes if cb.parent().isVisible()]
        checked = sum(1 for cb, _ in visible if cb.isChecked())
        self._summary_lbl.setText(f"{checked} of {len(visible)} duplicates selected")
        self._btn_trash.setEnabled(checked > 0)

    def _select_all(self) -> None:
        for cb, _ in self._checkboxes:
            if cb.parent().isVisible():
                cb.setChecked(True)
        self._update_summary()

    def _select_none(self) -> None:
        for cb, _ in self._checkboxes:
            cb.setChecked(False)
        self._update_summary()

    # ------------------------------------------------------------------
    # Folder picker
    # ------------------------------------------------------------------
    def _pick_folder(self) -> None:
        from PyQt6.QtWidgets import QFileDialog
        folder = QFileDialog.getExistingDirectory(self, "Select folder to scan")
        if folder:
            self._root = Path(folder)
            self._folder_lbl.setText(str(self._root))
            self._clear_list()
            self._summary_lbl.setText("")
            self._btn_trash.setEnabled(False)
            self._set_status("")

    # ------------------------------------------------------------------
    # Scan
    # ------------------------------------------------------------------
    def _run_scan(self) -> None:
        if self._root is None or not self._root.is_dir():
            self._set_status("Pick a folder first.", error=True)
            return

        self._btn_scan.setEnabled(False)
        self._clear_list()
        self._btn_trash.setEnabled(False)
        self._set_status("Scanning…")
        from PyQt6.QtWidgets import QApplication
        QApplication.processEvents()

        try:
            from bsfc.hash_deduper import HashDeduper

            def _prog(done: int, total: int) -> None:
                self._set_status(f"Hashing {done}/{total} files…")
                QApplication.processEvents()

            proposal = HashDeduper().scan(
                roots=[self._root],
                recursive=self._chk_recursive.isChecked(),
                on_progress=_prog,
            )

            if not proposal.groups:
                self._set_status("No duplicates found.")
                self._btn_scan.setEnabled(True)
                return

            # Build checklist — one group header + rows per group
            from bsfc.hash_deduper import _fmt_size
            for i, group in enumerate(proposal.groups, 1):
                # Group header
                hdr = QLabel(
                    f"Group {i}  —  {len(group.paths)} copies  "
                    f"({_fmt_size(group.size)} each,  "
                    f"waste: {_fmt_size(group.wasted_bytes())})"
                )
                hdr.setStyleSheet(
                    "color: #b45309; font-size: 10px; font-weight: bold; padding: 4px 0 2px 0;"
                )
                self._list_layout.addWidget(hdr)

                for j, path in enumerate(group.paths):
                    row_w = QWidget()
                    row_w.setStyleSheet("background: transparent;")
                    row_l = QHBoxLayout(row_w)
                    row_l.setContentsMargins(8, 0, 0, 0)
                    row_l.setSpacing(4)

                    cb = QCheckBox()
                    # Suggest keeping the oldest (j==0); pre-tick all others
                    cb.setChecked(j > 0)
                    cb.stateChanged.connect(self._update_summary)

                    try:
                        mtime = path.stat().st_mtime
                        from datetime import datetime
                        date_str = datetime.fromtimestamp(mtime).strftime("%Y-%m-%d")
                    except OSError:
                        date_str = "?"

                    tag = "  ← keep (oldest)" if j == 0 else ""
                    lbl = QLabel(f"{path.name}  [{date_str}]{tag}")
                    lbl.setStyleSheet("color: #374151; font-size: 10px;")
                    lbl.setToolTip(str(path))

                    row_l.addWidget(cb)
                    row_l.addWidget(lbl, 1)
                    self._list_layout.addWidget(row_w)
                    self._checkboxes.append((cb, path))

            self._update_summary()
            waste_str = _fmt_size(proposal.wasted_bytes())
            self._set_status(
                f"Found {proposal.total_groups} group(s), "
                f"{proposal.total_duplicates} extra cop(ies). "
                f"Reclaimable: {waste_str}"
            )

        except Exception as exc:
            self._set_status(f"Scan error: {exc}", error=True)
        finally:
            self._btn_scan.setEnabled(True)

    # ------------------------------------------------------------------
    # Trash
    # ------------------------------------------------------------------
    def _run_trash(self) -> None:
        selected = [p for cb, p in self._checkboxes if cb.isChecked() and cb.parent().isVisible()]
        if not selected:
            return

        from PyQt6.QtWidgets import QMessageBox
        msg = QMessageBox(self)
        msg.setWindowTitle("Confirm Delete Duplicates")
        msg.setText(f"Send {len(selected)} duplicate file(s) to the Recycle Bin?")
        msg.setDetailedText("\n".join(str(p) for p in selected[:20]))
        msg.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel)
        msg.setDefaultButton(QMessageBox.StandardButton.Yes)
        if msg.exec() != QMessageBox.StandardButton.Yes:
            self._set_status("Cancelled.")
            return

        try:
            from bsfc.clean_reviewer import send_to_trash
            succeeded, errors = send_to_trash(selected)

            # Hide trashed rows
            trashed_set = set(succeeded)
            for cb, p in self._checkboxes:
                if p in trashed_set:
                    cb.parent().setVisible(False)

            self._checkboxes = [(cb, p) for cb, p in self._checkboxes if cb.parent().isVisible()]
            self._update_summary()

            msg2 = f"Sent {len(succeeded)} file(s) to Recycle Bin."
            if errors:
                msg2 += f" {len(errors)} error(s)."
            self._set_status(msg2, error=bool(errors))

        except Exception as exc:
            self._set_status(f"Error: {exc}", error=True)


# ---------------------------------------------------------------------------
# ImageTagSection — tag images by download source URL, sort payment receipts
# ---------------------------------------------------------------------------

class ImageTagSection(QGroupBox if _PYQT6_AVAILABLE else object):
    """Scan images → read Zone.Identifier/EXIF source URLs → tag → sort payments."""

    def __init__(self, config: "BSFCConfig") -> None:
        if not _PYQT6_AVAILABLE:
            return
        super().__init__("Tag & Sort Images")
        self._config = config
        self._src_folder: "Path | None" = None
        self._out_folder: "Path | None" = None
        self._last_out: "Path | None" = None
        self._worker = None

        layout = QVBoxLayout(self)
        layout.setSpacing(6)

        # ── Source folder ────────────────────────────────────────────────
        src_row = QHBoxLayout()
        self._src_lbl = QLabel("Source: (none)")
        self._src_lbl.setWordWrap(True)
        self._src_lbl.setStyleSheet("color: rgba(0,0,0,0.50); font-size: 10px;")
        btn_src = QPushButton("Choose…")
        btn_src.clicked.connect(self._pick_source)
        src_row.addWidget(self._src_lbl, 1)
        src_row.addWidget(btn_src)
        layout.addLayout(src_row)

        # ── Output folder ────────────────────────────────────────────────
        out_row = QHBoxLayout()
        self._out_lbl = QLabel("Output: (subfolder of source)")
        self._out_lbl.setWordWrap(True)
        self._out_lbl.setStyleSheet("color: rgba(0,0,0,0.50); font-size: 10px;")
        btn_out = QPushButton("Choose…")
        btn_out.clicked.connect(self._pick_output)
        out_row.addWidget(self._out_lbl, 1)
        out_row.addWidget(btn_out)
        layout.addLayout(out_row)

        # ── Options ──────────────────────────────────────────────────────
        self._chk_recursive = QCheckBox("Include subfolders")
        self._chk_recursive.setChecked(True)
        layout.addWidget(self._chk_recursive)

        self._chk_payments = QCheckBox("Sort payments into named subfolders")
        self._chk_payments.setChecked(True)
        layout.addWidget(self._chk_payments)

        self._chk_copy = QCheckBox("Copy files (keep originals in place)")
        self._chk_copy.setChecked(False)
        layout.addWidget(self._chk_copy)

        # ── Image count label ────────────────────────────────────────────
        self._count_lbl = QLabel("")
        self._count_lbl.setStyleSheet("color: rgba(0,0,0,0.55); font-size: 10px;")
        layout.addWidget(self._count_lbl)

        # ── Progress bar ─────────────────────────────────────────────────
        self._progress = QProgressBar()
        self._progress.setVisible(False)
        self._progress.setTextVisible(True)
        layout.addWidget(self._progress)

        # ── Action buttons ────────────────────────────────────────────────
        btn_row = QHBoxLayout()
        self._btn_count = QPushButton("Count Images")
        self._btn_count.setEnabled(False)
        self._btn_count.clicked.connect(self._count_images)
        btn_row.addWidget(self._btn_count)

        self._btn_run = QPushButton("Run Tagging & Sort")
        self._btn_run.setEnabled(False)
        self._btn_run.clicked.connect(self._run)
        btn_row.addWidget(self._btn_run)
        layout.addLayout(btn_row)

        # ── Post-run buttons ──────────────────────────────────────────────
        post_row = QHBoxLayout()
        self._btn_open_out = QPushButton("Open Output Folder")
        self._btn_open_out.setEnabled(False)
        self._btn_open_out.clicked.connect(self._open_output)
        post_row.addWidget(self._btn_open_out)

        self._btn_open_catalog = QPushButton("Open Catalog CSV")
        self._btn_open_catalog.setEnabled(False)
        self._btn_open_catalog.clicked.connect(self._open_catalog)
        post_row.addWidget(self._btn_open_catalog)
        layout.addLayout(post_row)

        # ── Status label ──────────────────────────────────────────────────
        self._status_lbl = QLabel("")
        self._status_lbl.setWordWrap(True)
        self._status_lbl.setStyleSheet("color: #15803d; font-size: 10px;")
        layout.addWidget(self._status_lbl)

    # ------------------------------------------------------------------
    def _set_status(self, msg: str, error: bool = False) -> None:
        self._status_lbl.setText(msg)
        self._status_lbl.setStyleSheet(
            f"color: {'#dc2626' if error else '#15803d'}; font-size: 10px;"
        )
        if error:
            traceback.print_exc(file=sys.stderr)
            print(f"[ImageTagSection] {msg}", file=sys.stderr)

    # ------------------------------------------------------------------
    def _pick_source(self) -> None:
        from PyQt6.QtWidgets import QFileDialog
        folder = QFileDialog.getExistingDirectory(self, "Choose Source Image Folder")
        if folder:
            self._src_folder = Path(folder)
            self._src_lbl.setText(f"Source: {folder}")
            self._btn_count.setEnabled(True)
            self._btn_run.setEnabled(True)
            self._count_lbl.setText("")

    def _pick_output(self) -> None:
        from PyQt6.QtWidgets import QFileDialog
        folder = QFileDialog.getExistingDirectory(self, "Choose Output Folder")
        if folder:
            self._out_folder = Path(folder)
            self._out_lbl.setText(f"Output: {folder}")

    # ------------------------------------------------------------------
    def _count_images(self) -> None:
        if not self._src_folder:
            return
        try:
            from bsfc.image_tagger import scan_images
            imgs = scan_images(self._src_folder, self._chk_recursive.isChecked())
            self._count_lbl.setText(f"Found {len(imgs):,} image(s)")
        except Exception as exc:
            self._set_status(str(exc), error=True)

    # ------------------------------------------------------------------
    def _run(self) -> None:
        if not self._src_folder:
            self._set_status("Choose a source folder first.", error=True)
            return

        out = self._out_folder or (self._src_folder / "_tagged_output")
        self._last_out = out

        self._btn_run.setEnabled(False)
        self._btn_count.setEnabled(False)
        self._btn_open_out.setEnabled(False)
        self._btn_open_catalog.setEnabled(False)
        self._progress.setVisible(True)
        self._progress.setValue(0)
        self._set_status("Running…")

        recursive     = self._chk_recursive.isChecked()
        sort_pay      = self._chk_payments.isChecked()
        copy_not_move = self._chk_copy.isChecked()
        src           = self._src_folder

        def _cb(done: int, total: int, msg: str) -> None:
            pct = int(done / total * 100) if total else 0
            QTimer.singleShot(0, lambda p=pct: self._progress.setValue(p))
            QTimer.singleShot(0, lambda m=msg: self._count_lbl.setText(m))

        def _work() -> None:
            try:
                from bsfc.image_tagger import process_images
                result = process_images(
                    src, out,
                    recursive=recursive,
                    sort_payments=sort_pay,
                    copy_not_move=copy_not_move,
                    progress_cb=_cb,
                )
                QTimer.singleShot(0, lambda r=result: self._on_done(r))
            except Exception as exc:
                QTimer.singleShot(0, lambda e=exc: self._set_status(str(e), error=True))
                QTimer.singleShot(0, lambda: self._btn_run.setEnabled(True))
                QTimer.singleShot(0, lambda: self._btn_count.setEnabled(True))

        import threading
        self._worker = threading.Thread(target=_work, daemon=True)
        self._worker.start()

    def _on_done(self, result) -> None:
        self._progress.setValue(100)
        self._btn_run.setEnabled(True)
        self._btn_count.setEnabled(True)
        self._btn_open_out.setEnabled(True)
        self._btn_open_catalog.setEnabled(True)
        pay_note = ""
        if result.payment_sorted:
            pay_note = f", {result.payment_sorted:,} payment receipts sorted"
        self._set_status(
            f"Done — {result.tagged:,} images tagged{pay_note}. "
            f"{result.errors} error(s). Catalog saved."
        )

    def _open_output(self) -> None:
        if self._last_out:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._last_out)))

    def _open_catalog(self) -> None:
        if self._last_out:
            csv_path = self._last_out / "image_tag_catalog.csv"
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(csv_path)))


# ---------------------------------------------------------------------------
# AudioTagSection — genre-tag audio files and sort into genre subfolders
# ---------------------------------------------------------------------------

class AudioTagSection(QGroupBox if _PYQT6_AVAILABLE else object):
    """Resolve audio genre via metadata → MusicBrainz → LLM, sort into folders."""

    def __init__(self, config: "BSFCConfig") -> None:
        if not _PYQT6_AVAILABLE:
            return
        super().__init__("Tag & Sort Audio by Genre")
        self._config = config
        self._src_folder: "Path | None" = None
        self._out_folder: "Path | None" = None
        self._last_out: "Path | None" = None
        self._worker = None

        layout = QVBoxLayout(self)
        layout.setSpacing(6)

        # ── Source folder ────────────────────────────────────────────────
        src_row = QHBoxLayout()
        self._src_lbl = QLabel("Source: (none)")
        self._src_lbl.setWordWrap(True)
        self._src_lbl.setStyleSheet("color: rgba(0,0,0,0.50); font-size: 10px;")
        btn_src = QPushButton("Choose…")
        btn_src.clicked.connect(self._pick_source)
        src_row.addWidget(self._src_lbl, 1)
        src_row.addWidget(btn_src)
        layout.addLayout(src_row)

        # ── Output folder ────────────────────────────────────────────────
        out_row = QHBoxLayout()
        self._out_lbl = QLabel("Output: (subfolder of source)")
        self._out_lbl.setWordWrap(True)
        self._out_lbl.setStyleSheet("color: rgba(0,0,0,0.50); font-size: 10px;")
        btn_out = QPushButton("Choose…")
        btn_out.clicked.connect(self._pick_output)
        out_row.addWidget(self._out_lbl, 1)
        out_row.addWidget(btn_out)
        layout.addLayout(out_row)

        # ── Options ──────────────────────────────────────────────────────
        self._chk_recursive = QCheckBox("Include subfolders")
        self._chk_recursive.setChecked(True)
        layout.addWidget(self._chk_recursive)

        self._chk_mb = QCheckBox("MusicBrainz lookup (when no tag genre)")
        self._chk_mb.setChecked(True)
        layout.addWidget(self._chk_mb)

        self._chk_copy = QCheckBox("Copy files (keep originals in place)")
        self._chk_copy.setChecked(False)
        layout.addWidget(self._chk_copy)

        # ── LLM endpoint (chatbox server) ─────────────────────────────────
        llm_row = QHBoxLayout()
        llm_lbl = QLabel("LLM endpoint:")
        llm_lbl.setStyleSheet("font-size: 10px;")
        llm_row.addWidget(llm_lbl)
        self._llm_edit = QLineEdit()
        self._llm_edit.setPlaceholderText("http://127.0.0.1:8080/v1  (leave blank to skip)")
        self._llm_edit.setStyleSheet("font-size: 10px;")
        llm_row.addWidget(self._llm_edit, 1)
        layout.addLayout(llm_row)

        llm_note = QLabel(
            "LLM = chatbox llama-server. Only used when no tag + no MusicBrainz hit."
        )
        llm_note.setStyleSheet("color: rgba(0,0,0,0.45); font-size: 9px;")
        llm_note.setWordWrap(True)
        layout.addWidget(llm_note)

        # ── File count label ──────────────────────────────────────────────
        self._count_lbl = QLabel("")
        self._count_lbl.setStyleSheet("color: rgba(0,0,0,0.55); font-size: 10px;")
        layout.addWidget(self._count_lbl)

        # ── Progress bar ──────────────────────────────────────────────────
        self._progress = QProgressBar()
        self._progress.setVisible(False)
        self._progress.setTextVisible(True)
        layout.addWidget(self._progress)

        # ── Action buttons ────────────────────────────────────────────────
        btn_row = QHBoxLayout()
        self._btn_count = QPushButton("Count Audio Files")
        self._btn_count.setEnabled(False)
        self._btn_count.clicked.connect(self._count_files)
        btn_row.addWidget(self._btn_count)

        self._btn_run = QPushButton("Run Genre Sort")
        self._btn_run.setEnabled(False)
        self._btn_run.clicked.connect(self._run)
        btn_row.addWidget(self._btn_run)
        layout.addLayout(btn_row)

        # ── Post-run buttons ──────────────────────────────────────────────
        post_row = QHBoxLayout()
        self._btn_open_out = QPushButton("Open Output Folder")
        self._btn_open_out.setEnabled(False)
        self._btn_open_out.clicked.connect(self._open_output)
        post_row.addWidget(self._btn_open_out)

        self._btn_open_catalog = QPushButton("Open Catalog CSV")
        self._btn_open_catalog.setEnabled(False)
        self._btn_open_catalog.clicked.connect(self._open_catalog)
        post_row.addWidget(self._btn_open_catalog)
        layout.addLayout(post_row)

        # ── Status ────────────────────────────────────────────────────────
        self._status_lbl = QLabel("")
        self._status_lbl.setWordWrap(True)
        self._status_lbl.setStyleSheet("color: #15803d; font-size: 10px;")
        layout.addWidget(self._status_lbl)

    # ------------------------------------------------------------------
    def _set_status(self, msg: str, error: bool = False) -> None:
        self._status_lbl.setText(msg)
        self._status_lbl.setStyleSheet(
            f"color: {'#dc2626' if error else '#15803d'}; font-size: 10px;"
        )
        if error:
            traceback.print_exc(file=sys.stderr)
            print(f"[AudioTagSection] {msg}", file=sys.stderr)

    def _pick_source(self) -> None:
        from PyQt6.QtWidgets import QFileDialog
        folder = QFileDialog.getExistingDirectory(self, "Choose Source Audio Folder")
        if folder:
            self._src_folder = Path(folder)
            self._src_lbl.setText(f"Source: {folder}")
            self._btn_count.setEnabled(True)
            self._btn_run.setEnabled(True)

    def _pick_output(self) -> None:
        from PyQt6.QtWidgets import QFileDialog
        folder = QFileDialog.getExistingDirectory(self, "Choose Output Folder")
        if folder:
            self._out_folder = Path(folder)
            self._out_lbl.setText(f"Output: {folder}")

    def _count_files(self) -> None:
        if not self._src_folder:
            return
        try:
            from bsfc.audio_tagger import scan_audio
            files = scan_audio(self._src_folder, self._chk_recursive.isChecked())
            self._count_lbl.setText(f"Found {len(files):,} audio file(s)")
        except Exception as exc:
            self._set_status(str(exc), error=True)

    def _run(self) -> None:
        if not self._src_folder:
            self._set_status("Choose a source folder first.", error=True)
            return

        out = self._out_folder or (self._src_folder / "_genre_sorted")
        self._last_out = out

        self._btn_run.setEnabled(False)
        self._btn_count.setEnabled(False)
        self._btn_open_out.setEnabled(False)
        self._btn_open_catalog.setEnabled(False)
        self._progress.setVisible(True)
        self._progress.setValue(0)
        self._set_status("Running…")

        src           = self._src_folder
        recursive     = self._chk_recursive.isChecked()
        use_mb        = self._chk_mb.isChecked()
        llm_endpoint  = self._llm_edit.text().strip()
        copy_not_move = self._chk_copy.isChecked()

        def _cb(done: int, total: int, msg: str) -> None:
            pct = int(done / total * 100) if total else 0
            QTimer.singleShot(0, lambda p=pct: self._progress.setValue(p))
            QTimer.singleShot(0, lambda m=msg: self._count_lbl.setText(m))

        def _work() -> None:
            try:
                from bsfc.audio_tagger import process_audio
                result = process_audio(
                    src, out,
                    recursive=recursive,
                    use_musicbrainz=use_mb,
                    llm_endpoint=llm_endpoint,
                    copy_not_move=copy_not_move,
                    progress_cb=_cb,
                )
                QTimer.singleShot(0, lambda r=result: self._on_done(r))
            except Exception as exc:
                QTimer.singleShot(0, lambda e=exc: self._set_status(str(e), error=True))
                QTimer.singleShot(0, lambda: self._btn_run.setEnabled(True))
                QTimer.singleShot(0, lambda: self._btn_count.setEnabled(True))

        import threading
        self._worker = threading.Thread(target=_work, daemon=True)
        self._worker.start()

    def _on_done(self, result) -> None:
        self._progress.setValue(100)
        self._btn_run.setEnabled(True)
        self._btn_count.setEnabled(True)
        self._btn_open_out.setEnabled(True)
        self._btn_open_catalog.setEnabled(True)
        sources = []
        if result.from_tag:     sources.append(f"{result.from_tag} from tags")
        if result.from_mb:      sources.append(f"{result.from_mb} via MusicBrainz")
        if result.from_llm:     sources.append(f"{result.from_llm} via LLM")
        if result.unknown:      sources.append(f"{result.unknown} unknown")
        detail = " | ".join(sources) if sources else ""
        self._set_status(
            f"Done — {result.tagged:,} files sorted. {detail}. "
            f"{result.errors} error(s). Catalog saved."
        )

    def _open_output(self) -> None:
        if self._last_out:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._last_out)))

    def _open_catalog(self) -> None:
        if self._last_out:
            csv_path = self._last_out / "audio_genre_catalog.csv"
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(csv_path)))
