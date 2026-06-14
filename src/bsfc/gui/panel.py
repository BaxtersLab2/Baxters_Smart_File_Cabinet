"""BSFC Control Panel — frameless floating window with custom title bar (I-1)."""

from __future__ import annotations

from pathlib import Path

from bsfc.config import BSFCConfig
from bsfc.logger import BSFCLogger

try:
    from PyQt6.QtCore import (
        Qt, QTimer, QPropertyAnimation, QEasingCurve, QPoint,
        QByteArray,
    )
    from PyQt6.QtWidgets import (
        QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QLabel,
        QPushButton, QSizeGrip, QApplication, QStackedWidget,
    )
    from PyQt6.QtGui import (
        QFont, QShortcut, QKeySequence, QMouseEvent,
    )
    from PyQt6.QtWidgets import QTextEdit, QDialog, QScrollBar, QCheckBox
    _PYQT6_AVAILABLE = True
except ImportError:
    _PYQT6_AVAILABLE = False


# ---------------------------------------------------------------------------
# Stylesheet constants per spec I-1
# ---------------------------------------------------------------------------
ACCENT = "#0078d4"
BG_PANEL = "#eceef2"
BG_SECTION = "#f5f6fa"
RADIUS_PANEL = "8px"
RADIUS_SECTION = "4px"
RADIUS_BUTTON = "4px"
FONT_FAMILY = '"Inter", system-ui, sans-serif'

_PANEL_STYLESHEET = f"""
QMainWindow {{
    background: transparent;
    font-family: {FONT_FAMILY};
    color: #1e1e2e;
}}
QWidget {{
    font-family: {FONT_FAMILY};
    color: #1e1e2e;
}}
QGroupBox {{
    background: {BG_SECTION};
    border: 1px solid rgba(0, 0, 0, 0.10);
    border-radius: {RADIUS_SECTION};
    margin-top: 8px;
    padding: 8px;
}}
QGroupBox::title {{
    color: {ACCENT};
    subcontrol-position: top left;
    padding: 4px 8px;
    font-weight: 600;
}}
QPushButton {{
    background: #dde1e8;
    border: 1.5px solid #000000;
    border-radius: {RADIUS_BUTTON};
    color: #1e1e2e;
    height: 32px;
    padding: 0 12px;
}}
QPushButton:hover {{
    background: rgba(0, 120, 212, 0.14);
    border-color: {ACCENT};
}}
QLabel {{
    color: #1e1e2e;
}}
QLineEdit, QTextEdit, QSpinBox, QComboBox, QTimeEdit {{
    background: #ffffff;
    border: 1px solid rgba(0, 0, 0, 0.14);
    border-radius: {RADIUS_BUTTON};
    color: #1e1e2e;
    padding: 4px 8px;
}}
QCheckBox {{
    color: #1e1e2e;
}}
QCheckBox::indicator {{
    width: 16px;
    height: 16px;
}}
"""


class BSFCPanel:
    """
    Frameless floating always-on-top control panel per spec I-1.
    Custom title bar with drag, collapse button, close button.
    Hotkeys: CTRL+SHIFT+F toggle, ESC collapse.
    Fade in/out animations.
    Wraps a QMainWindow; gracefully does nothing if PyQt6 is absent.
    """

    def __init__(self, config: BSFCConfig, logger: BSFCLogger) -> None:
        self._config = config
        self._logger = logger
        self._window: "_BSFCWindow | None" = None

        if _PYQT6_AVAILABLE:
            self._window = _BSFCWindow(config, logger)

    def show(self) -> None:
        if self._window is not None:
            self._window.show()
            self._window._fade_in()

    def hide(self) -> None:
        if self._window is not None:
            self._window._fade_out()

    def close(self) -> None:
        if self._window is not None:
            self._window.close()

    def update_status(self, text: str) -> None:
        if self._window is not None:
            QTimer.singleShot(0, lambda t=text: self._window._set_status(t))


if _PYQT6_AVAILABLE:
    class _BSFCWindow(QMainWindow):
        """Internal QMainWindow subclass — frameless with custom title bar."""

        def __init__(self, config: BSFCConfig, logger: BSFCLogger) -> None:
            super().__init__()
            self._config = config
            self._logger = logger
            self._drag_pos: QPoint | None = None
            self._collapsed = False

            # --- Window flags: frameless ---
            self.setWindowFlags(
                Qt.WindowType.FramelessWindowHint
                | Qt.WindowType.Window
            )
            self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
            self.setWindowTitle("Smart File Cabinet")
            self.setMinimumSize(280, 400)
            self.resize(360, 600)
            self.setStyleSheet(_PANEL_STYLESHEET)

            # --- Central widget ---
            central = QWidget()
            central.setStyleSheet(
                "QWidget#bsfcCentral {"
                "  background: " + BG_PANEL + ";"
                "  border: 1.5px solid #000000;"
                "  border-radius: 10px;"
                "}"
            )
            central.setObjectName("bsfcCentral")
            self._main_layout = QVBoxLayout(central)
            self._main_layout.setSpacing(12)
            self._main_layout.setContentsMargins(16, 16, 16, 16)

            # --- Custom title bar ---
            self._title_bar = self._build_title_bar()
            self._main_layout.addWidget(self._title_bar)

            # --- Navigation stack (page 0 = main menu, pages 1-N = sections) ---
            self._nav_stack = QStackedWidget()
            self._nav_stack.setStyleSheet("QStackedWidget { background: transparent; }")
            self._main_layout.addWidget(self._nav_stack, 1)

            # --- Status label ---
            self._status_label = QLabel("Idle")
            self._status_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self._status_label.setStyleSheet(f"color: {ACCENT}; font-size: 11px;")
            self._main_layout.addWidget(self._status_label)

            # --- Server beacon bar ---
            self._beacon_bar = self._build_beacon_bar()
            self._main_layout.addWidget(self._beacon_bar)
            self._beacon_blink_state = True
            self._beacon_blink_timer = QTimer(self)
            self._beacon_blink_timer.timeout.connect(self._blink_beacon)
            self._beacon_poll_timer = QTimer(self)
            self._beacon_poll_timer.timeout.connect(self._poll_server_async)
            self._beacon_poll_timer.start(30_000)
            # First poll after a short delay so the window opens fast
            QTimer.singleShot(800, self._poll_server_async)

            # --- Resize grip ---
            grip = QSizeGrip(self)
            self._main_layout.addWidget(
                grip, 0, Qt.AlignmentFlag.AlignBottom | Qt.AlignmentFlag.AlignRight
            )

            self.setCentralWidget(central)

            # --- Build sections ---
            self._build_sections()

            # --- Hotkeys ---
            self._setup_hotkeys()

            # --- Drop shadow ---
            try:
                from PyQt6.QtWidgets import QGraphicsDropShadowEffect
                shadow = QGraphicsDropShadowEffect(self)
                shadow.setBlurRadius(16)
                shadow.setOffset(0, 4)
                shadow.setColor(Qt.GlobalColor.black)
                central.setGraphicsEffect(shadow)
            except Exception:
                pass

        # ---- Beacon bar ----
        def _build_beacon_bar(self) -> QWidget:
            bar = QWidget()
            bar.setFixedHeight(24)
            bar.setStyleSheet("background: transparent;")
            row = QHBoxLayout(bar)
            row.setContentsMargins(6, 0, 6, 0)
            row.setSpacing(6)

            self._beacon_dot = QLabel()
            self._beacon_dot.setFixedSize(10, 10)
            self._beacon_dot.setStyleSheet(
                "background: #6b7280; border-radius: 5px;"
            )
            row.addWidget(self._beacon_dot)

            self._beacon_label = QLabel("AI Server: checking…")
            self._beacon_label.setStyleSheet(
                "color: #6b7280; font-size: 10px;"
            )
            row.addWidget(self._beacon_label)
            row.addStretch()

            _dbg_btn_style = (
                "QPushButton {"
                "  background: rgba(0,0,0,0.07);"
                "  border: 1px solid rgba(0,0,0,0.15);"
                "  border-radius: 3px;"
                "  color: #1e1e2e;"
                "  font-size: 10px;"
                "  padding: 0 6px;"
                "}"
                "QPushButton:hover { background: rgba(0,120,212,0.15); border-color: #0078d4; }"
            )
            dbg_btn = QPushButton("> Debug")
            dbg_btn.setFixedHeight(18)
            dbg_btn.setToolTip("Open floating debug terminal")
            dbg_btn.setStyleSheet(_dbg_btn_style)
            dbg_btn.clicked.connect(self._open_debug_terminal)
            row.addWidget(dbg_btn)

            self._debug_terminal: "_DebugTerminal | None" = None
            return bar

        def _open_debug_terminal(self) -> None:
            if self._debug_terminal is None or not self._debug_terminal.isVisible():
                self._debug_terminal = _DebugTerminal(parent=None)
                self._debug_terminal.show()
            else:
                self._debug_terminal.raise_()
                self._debug_terminal.activateWindow()

        def _poll_server_async(self) -> None:
            import threading
            from bsfc.comfyui_client import ComfyUIClient
            cfg = self._config

            def _work() -> None:
                try:
                    ok = ComfyUIClient(cfg, None).ping()
                except Exception:
                    ok = False
                QTimer.singleShot(0, lambda: self._set_beacon(ok))

            threading.Thread(target=_work, daemon=True).start()

        def _set_beacon(self, online: bool) -> None:
            if online:
                self._beacon_dot.setStyleSheet(
                    "background: #16a34a; border-radius: 5px;"
                )
                self._beacon_label.setText("AI Server: Online")
                self._beacon_label.setStyleSheet("color: #16a34a; font-size: 10px;")
                self._beacon_blink_timer.start(900)
            else:
                self._beacon_blink_timer.stop()
                self._beacon_dot.setStyleSheet(
                    "background: #6b7280; border-radius: 5px;"
                )
                self._beacon_label.setText("AI Server: Offline")
                self._beacon_label.setStyleSheet("color: #6b7280; font-size: 10px;")

        def _blink_beacon(self) -> None:
            self._beacon_blink_state = not self._beacon_blink_state
            color = "#16a34a" if self._beacon_blink_state else "#bbf7d0"
            self._beacon_dot.setStyleSheet(
                f"background: {color}; border-radius: 5px;"
            )

        # ---- Title bar ----
        def _build_title_bar(self) -> QWidget:
            bar = QWidget()
            bar.setFixedHeight(36)
            bar.setStyleSheet("background: transparent;")
            layout = QHBoxLayout(bar)
            layout.setContentsMargins(4, 0, 4, 0)

            _btn_base = (
                "QPushButton {"
                "  background: transparent;"
                "  border: 1.5px solid #000000;"
                "  color: #000000;"
                "  font-size: 20px;"
                "  font-weight: bold;"
                "  border-radius: 6px;"
                "}"
                "QPushButton:hover { background: rgba(0,0,0,0.10); }"
            )

            self._back_btn = QPushButton("< Back")
            self._back_btn.setFixedHeight(28)
            self._back_btn.setStyleSheet(_btn_base)
            self._back_btn.setToolTip("Back to menu (Escape)")
            self._back_btn.clicked.connect(self._navigate_back)
            self._back_btn.hide()
            layout.addWidget(self._back_btn)

            self._title_lbl = QLabel("Smart File Cabinet")
            self._title_lbl.setStyleSheet(
                f"color: {ACCENT}; font-weight: bold; font-size: 14px;"
            )
            layout.addWidget(self._title_lbl)

            layout.addStretch()

            collapse_btn = QPushButton("-")
            collapse_btn.setFixedSize(28, 28)
            collapse_btn.setStyleSheet(
                "QPushButton {"
                "  background: #9ca3af;"
                "  border: 1.5px solid #000000;"
                "  color: #000000;"
                "  font-size: 18px;"
                "  font-weight: bold;"
                "  border-radius: 6px;"
                "  padding: 0px;"
                "}"
                "QPushButton:hover { background: #6b7280; border-color: #000000; }"
            )
            collapse_btn.setToolTip("Minimise")
            collapse_btn.clicked.connect(self.showMinimized)
            layout.addWidget(collapse_btn)

            close_btn = QPushButton("X")
            close_btn.setFixedSize(28, 28)
            close_btn.setStyleSheet(
                "QPushButton {"
                "  background: #dc2626;"
                "  border: 1.5px solid #000000;"
                "  color: #000000;"
                "  font-size: 14px;"
                "  font-weight: bold;"
                "  border-radius: 6px;"
                "  padding: 0px;"
                "}"
                "QPushButton:hover { background: #b91c1c; border-color: #000000; }"
            )
            close_btn.setToolTip("Close")
            close_btn.clicked.connect(self.hide)
            layout.addWidget(close_btn)

            return bar

        # ---- Sections / Navigation ----
        def _build_sections(self) -> None:
            from bsfc.gui.sections import (
                SystemStateSection,
                ManualControlSection,
                SchedulingSection,
                StatusSummarySection,
                QuickAccessSection,
                CabinetToolsSection,
                SortFolderSection,
                CleanFolderSection,
                ArchiveFolderSection,
                BackupCatalogSection,
                DuplicateHashSection,
                ImageTagSection,
                AudioTagSection,
            )
            self.section_sort      = SortFolderSection(self._config)
            self.section_clean     = CleanFolderSection(self._config)
            self.section_dedup     = DuplicateHashSection(self._config)
            self.section_archive   = ArchiveFolderSection(self._config)
            self.section_backup    = BackupCatalogSection(self._config)
            self.section_state     = SystemStateSection(self._config)
            self.section_manual    = ManualControlSection(self._config)
            self.section_schedule  = SchedulingSection(self._config)
            self.section_status    = StatusSummarySection(self._config)
            self.section_quick     = QuickAccessSection(self._config)
            self.section_cabinet   = CabinetToolsSection(self._config)
            self.section_imgtag    = ImageTagSection(self._config)
            self.section_audiotag  = AudioTagSection(self._config)

            self._nav_entries = [
                ("Sort Folder",          self.section_sort),
                ("Clean Folder",         self.section_clean),
                ("Find Duplicates",      self.section_dedup),
                ("Archive Folder",       self.section_archive),
                ("Backup Catalog",       self.section_backup),
                ("Tag & Sort Images",    self.section_imgtag),
                ("Tag & Sort Audio",     self.section_audiotag),
                ("System State",         self.section_state),
                ("Manual Control",       self.section_manual),
                ("Scheduling",           self.section_schedule),
                ("Status Summary",       self.section_status),
                ("Quick Access",         self.section_quick),
                ("Cabinet Tools",        self.section_cabinet),
            ]

            # Page 0: main menu
            self._nav_stack.addWidget(self._build_main_menu(self._nav_entries))
            # Pages 1-N: section widgets
            for _, section in self._nav_entries:
                self._nav_stack.addWidget(section)

        def _build_main_menu(self, entries: list) -> QWidget:
            """Returns a widget with one large button per section entry."""
            container = QWidget()
            container.setStyleSheet("background: transparent;")
            layout = QVBoxLayout(container)
            layout.setSpacing(6)
            layout.setContentsMargins(0, 4, 0, 4)

            _menu_btn_style = (
                "QPushButton {"
                f"  background: {BG_SECTION};"
                "  border: 1px solid rgba(0,0,0,0.10);"
                f"  border-radius: {RADIUS_BUTTON};"
                "  color: #1e1e2e;"
                "  font-size: 13px;"
                "  text-align: left;"
                "  padding: 0 14px;"
                "}"
                f"QPushButton:hover {{ background: rgba(0,120,212,0.10); border-color: {ACCENT}; }}"
            )

            for i, (name, _) in enumerate(entries):
                btn = QPushButton(name)
                btn.setMinimumHeight(38)
                btn.setStyleSheet(_menu_btn_style)
                # page index i+1 because page 0 is the menu itself
                btn.clicked.connect(
                    lambda checked, idx=i + 1, n=name: self._navigate_to(idx, n)
                )
                layout.addWidget(btn)

            layout.addStretch()
            return container

        def _navigate_to(self, page_index: int, title: str) -> None:
            self._nav_stack.setCurrentIndex(page_index)
            self._title_lbl.setText(title)
            self._back_btn.show()

        def _navigate_back(self) -> None:
            self._nav_stack.setCurrentIndex(0)
            self._title_lbl.setText("Smart File Cabinet")
            self._back_btn.hide()

        # ---- Hotkeys ----
        def _setup_hotkeys(self) -> None:
            QShortcut(QKeySequence("Ctrl+Shift+F"), self, self.toggle_visibility)
            QShortcut(QKeySequence("Escape"), self, self._esc_handler)

        def _esc_handler(self) -> None:
            if self._nav_stack.currentIndex() != 0:
                self._navigate_back()
            else:
                self.collapse()

        # ---- Toggle / Collapse / Expand ----
        def toggle_visibility(self) -> None:
            if self.isVisible():
                self._fade_out()
            else:
                self.show()
                self._fade_in()

        def collapse(self) -> None:
            if self._collapsed:
                return
            self._collapsed = True
            self._nav_stack.setMaximumHeight(0)
            self._nav_stack.hide()

        def expand(self) -> None:
            if not self._collapsed:
                return
            self._collapsed = False
            self._nav_stack.setMaximumHeight(16777215)
            self._nav_stack.show()

        def _toggle_collapse(self) -> None:
            if self._collapsed:
                self.expand()
            else:
                self.collapse()

        # ---- Animation helpers ----
        def _fade_in(self) -> None:
            try:
                anim = QPropertyAnimation(self, QByteArray(b"windowOpacity"))
                anim.setDuration(150)
                anim.setStartValue(0.0)
                anim.setEndValue(0.95)
                anim.setEasingCurve(QEasingCurve.Type.OutCubic)
                anim.start()
                self._fade_anim = anim  # prevent GC
            except Exception:
                self.setWindowOpacity(0.95)

        def _fade_out(self) -> None:
            try:
                anim = QPropertyAnimation(self, QByteArray(b"windowOpacity"))
                anim.setDuration(150)
                anim.setStartValue(0.95)
                anim.setEndValue(0.0)
                anim.setEasingCurve(QEasingCurve.Type.InCubic)
                anim.finished.connect(self.hide)
                anim.start()
                self._fade_anim = anim
            except Exception:
                self.hide()

        # ---- Drag via title bar ----
        def mousePressEvent(self, event: "QMouseEvent") -> None:
            if event.button() == Qt.MouseButton.LeftButton:
                # Only drag when clicking on title bar area
                title_rect = self._title_bar.geometry()
                if title_rect.contains(event.pos()):
                    self._drag_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
                    event.accept()

        def mouseMoveEvent(self, event: "QMouseEvent") -> None:
            if self._drag_pos is not None and event.buttons() & Qt.MouseButton.LeftButton:
                self.move(event.globalPosition().toPoint() - self._drag_pos)
                event.accept()

        def mouseReleaseEvent(self, event: "QMouseEvent") -> None:
            self._drag_pos = None

        # ---- Status ----
        def _set_status(self, text: str) -> None:
            self._status_label.setText(text)


if _PYQT6_AVAILABLE:
    import io
    import sys as _sys
    import threading as _threading

    class _OutputRedirector(io.TextIOBase):
        """Captures writes to stdout/stderr and forwards to a Qt signal-safe callback."""
        def __init__(self, original, callback):
            super().__init__()
            self._original = original
            self._callback = callback

        def write(self, text: str) -> int:
            if text:
                self._original.write(text)        # keep normal console output
                QTimer.singleShot(0, lambda t=text: self._callback(t))
            return len(text)

        def flush(self):
            self._original.flush()

    class _DebugTerminal(QDialog):
        """Floating always-on-top terminal that mirrors stdout + stderr in real time."""

        MAX_LINES = 2000  # rolling buffer limit

        def __init__(self, parent=None) -> None:
            super().__init__(parent, Qt.WindowType.Window | Qt.WindowType.WindowStaysOnTopHint)
            self.setWindowTitle("Debug Terminal")
            self.resize(660, 380)
            self.setStyleSheet(
                "QDialog { background: #1e1e2e; }"
                "QTextEdit { background: #1e1e2e; color: #a6e3a1; font-family: 'Consolas', monospace;"
                "            font-size: 12px; border: none; }"
                "QPushButton { background: #313244; border: 1px solid #45475a; border-radius: 4px;"
                "              color: #cdd6f4; padding: 2px 10px; }"
                "QPushButton:hover { background: #45475a; }"
            )

            layout = QVBoxLayout(self)
            layout.setContentsMargins(4, 4, 4, 4)
            layout.setSpacing(4)

            # toolbar
            toolbar = QHBoxLayout()
            clear_btn = QPushButton("Clear")
            clear_btn.setFixedHeight(22)
            clear_btn.clicked.connect(self._clear)
            toolbar.addWidget(clear_btn)

            self._autoscroll_chk = QCheckBox("Auto-scroll")
            self._autoscroll_chk.setChecked(True)
            self._autoscroll_chk.setStyleSheet("color: #cdd6f4; font-size: 11px;")
            toolbar.addWidget(self._autoscroll_chk)
            toolbar.addStretch()

            lbl = QLabel("stdout + stderr  |  live")
            lbl.setStyleSheet("color: #6c7086; font-size: 10px;")
            toolbar.addWidget(lbl)
            layout.addLayout(toolbar)

            # output area
            self._output = QTextEdit()
            self._output.setReadOnly(True)
            layout.addWidget(self._output)

            # redirect streams
            self._orig_stdout = _sys.stdout
            self._orig_stderr = _sys.stderr
            _sys.stdout = _OutputRedirector(_sys.stdout, self._append)
            _sys.stderr = _OutputRedirector(_sys.stderr, self._append_err)

            self._append("[debug terminal attached]\n")

        def _append(self, text: str) -> None:
            from PyQt6.QtGui import QTextCursor
            cursor = self._output.textCursor()
            cursor.movePosition(QTextCursor.MoveOperation.End)
            cursor.insertText(text)
            self._output.setTextCursor(cursor)
            if self._autoscroll_chk.isChecked():
                sb = self._output.verticalScrollBar()
                sb.setValue(sb.maximum())

        def _append_err(self, text: str) -> None:
            """Stderr in red."""
            from PyQt6.QtGui import QTextCursor, QColor, QTextCharFormat
            cursor = self._output.textCursor()
            cursor.movePosition(QTextCursor.MoveOperation.End)
            fmt = QTextCharFormat()
            fmt.setForeground(QColor("#f38ba8"))
            cursor.setCharFormat(fmt)
            cursor.insertText(text)
            reset = QTextCharFormat()
            reset.setForeground(QColor("#a6e3a1"))
            cursor.setCharFormat(reset)
            self._output.setTextCursor(cursor)
            if self._autoscroll_chk.isChecked():
                sb = self._output.verticalScrollBar()
                sb.setValue(sb.maximum())

        def _trim(self) -> None:
            from PyQt6.QtGui import QTextCursor
            doc = self._output.document()
            while doc.blockCount() > self.MAX_LINES:
                cursor = self._output.textCursor()
                cursor.movePosition(QTextCursor.MoveOperation.Start)
                cursor.select(QTextCursor.SelectionType.LineUnderCursor)
                cursor.removeSelectedText()
                cursor.deleteChar()

        def _clear(self) -> None:
            self._output.clear()

        def closeEvent(self, event) -> None:
            # Restore original streams
            _sys.stdout = self._orig_stdout
            _sys.stderr = self._orig_stderr
            super().closeEvent(event)
