"""Duplicate Review Dialog — approve/resolve duplicate groups from the GUI."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from bsfc.config import BSFCConfig
    from bsfc.logger import BSFCLogger
    from bsfc.cabinet_manager import CabinetManager
    from bsfc.metadata_normalizer import MetadataNormalizer

try:
    from PyQt6.QtCore import Qt, pyqtSignal
    from PyQt6.QtWidgets import (
        QDialog, QDialogButtonBox, QVBoxLayout, QHBoxLayout,
        QLabel, QPushButton, QWidget, QScrollArea, QFrame,
        QLineEdit, QMessageBox, QSizePolicy,
    )
    from PyQt6.QtGui import QFont, QDesktopServices
    from PyQt6.QtCore import QUrl
    _PYQT6_AVAILABLE = True
except ImportError:
    _PYQT6_AVAILABLE = False

ACCENT = "#00E0FF"
BG = "rgba(30, 30, 40, 255)"
BG_CARD = "rgba(255,255,255,10)"
_STYLESHEET = f"""
QDialog {{
    background: #1E1E28;
    color: white;
    font-family: "Inter", system-ui, sans-serif;
}}
QLabel {{ color: white; }}
QLineEdit {{
    background: rgba(255,255,255,0.06);
    border: 1px solid rgba(255,255,255,0.15);
    border-radius: 4px;
    color: white;
    padding: 4px 8px;
}}
QPushButton {{
    background: rgba(255,255,255,0.08);
    border: 1px solid rgba(255,255,255,0.12);
    border-radius: 4px;
    color: white;
    padding: 4px 10px;
    min-height: 28px;
}}
QPushButton:hover {{ background: rgba(0,224,255,0.15); }}
QPushButton:disabled {{ color: rgba(255,255,255,0.3); }}
QScrollArea {{ border: none; background: transparent; }}
QFrame#card {{
    background: rgba(255,255,255,0.05);
    border: 1px solid rgba(255,255,255,0.10);
    border-radius: 6px;
}}
"""


class DuplicateReviewDialog(QDialog if _PYQT6_AVAILABLE else object):
    """
    Modal dialog presenting each duplicate group one at a time.

    Actions available per group:
        • Delete Duplicate     — send duplicate to OS recycle / permanent delete
        • Keep Newest          — quarantine the older copy
        • Rename Duplicate     — rename the duplicate in place
        • Zip + File Both      — zip both into cabinet, mark filing location
        • Skip                 — leave this group untouched
        • Open Primary / Dupe — reveal in file manager

    Emits ``resolved(action, primary, duplicate)`` after each decision.
    """

    resolved = pyqtSignal(str, str, str) if _PYQT6_AVAILABLE else None  # type: ignore[assignment]

    def __init__(
        self,
        groups: list[dict],
        cabinet: "CabinetManager",
        normalizer: "MetadataNormalizer",
        config: "BSFCConfig",
        parent=None,
    ) -> None:
        if not _PYQT6_AVAILABLE:
            return
        super().__init__(parent)
        self._groups   = list(groups)      # [{primary, duplicates, rule, confidence}]
        self._cabinet  = cabinet
        self._normalizer = normalizer
        self._config   = config
        self._idx      = 0                 # current group index

        self.setWindowTitle("Duplicate Review")
        self.setMinimumSize(640, 480)
        self.setStyleSheet(_STYLESHEET)

        root = QVBoxLayout(self)
        root.setSpacing(12)
        root.setContentsMargins(16, 16, 16, 16)

        # ── Counter label ──────────────────────────────────────────────────
        self._counter_lbl = QLabel()
        self._counter_lbl.setStyleSheet(f"color: {ACCENT}; font-weight: bold; font-size: 12px;")
        root.addWidget(self._counter_lbl)

        # ── Scroll area for the group card ─────────────────────────────────
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._card_container = QWidget()
        self._card_layout = QVBoxLayout(self._card_container)
        self._card_layout.setSpacing(8)
        scroll.setWidget(self._card_container)
        root.addWidget(scroll)

        # ── Action buttons row ─────────────────────────────────────────────
        btn_row = QHBoxLayout()
        btn_row.setSpacing(6)

        self._btn_delete  = QPushButton("Delete Duplicate")
        self._btn_newest  = QPushButton("Keep Newest")
        self._btn_rename  = QPushButton("Rename Dupe…")
        self._btn_zip     = QPushButton("Zip + File Both")
        self._btn_skip    = QPushButton("Skip →")
        self._btn_done    = QPushButton("Done")
        self._btn_done.setStyleSheet(
            "QPushButton { background: rgba(0,224,255,0.2); border-color: #00E0FF; }"
        )

        for btn in [self._btn_delete, self._btn_newest, self._btn_rename,
                    self._btn_zip, self._btn_skip, self._btn_done]:
            btn_row.addWidget(btn)

        root.addLayout(btn_row)

        # ── Wire up ────────────────────────────────────────────────────────
        self._btn_delete.clicked.connect(self._action_delete)
        self._btn_newest.clicked.connect(self._action_keep_newest)
        self._btn_rename.clicked.connect(self._action_rename)
        self._btn_zip.clicked.connect(self._action_zip)
        self._btn_skip.clicked.connect(self._action_skip)
        self._btn_done.clicked.connect(self.accept)

        self._show_group()

    # ── Navigation ─────────────────────────────────────────────────────────

    def _show_group(self) -> None:
        """Render the current group into the card area."""
        # Clear previous card
        while self._card_layout.count():
            item = self._card_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        if self._idx >= len(self._groups):
            self._counter_lbl.setText("All groups reviewed.")
            for btn in [self._btn_delete, self._btn_newest,
                        self._btn_rename, self._btn_zip, self._btn_skip]:
                btn.setEnabled(False)
            return

        group = self._groups[self._idx]
        total = len(self._groups)
        self._counter_lbl.setText(
            f"Group {self._idx + 1} of {total}  —  Rule: {group.get('rule', '?')}  "
            f"(confidence {float(group.get('confidence', 1.0)):.0%})"
        )

        primary = Path(group.get("primary") or "")
        duplicates = [Path(d) for d in group.get("duplicates", [])]

        # Primary file card
        self._card_layout.addWidget(_file_card("PRIMARY (keep candidate)", primary))

        for dup in duplicates:
            self._card_layout.addWidget(_file_card("DUPLICATE", dup))

    def _advance(self) -> None:
        self._idx += 1
        self._show_group()

    # ── Actions ────────────────────────────────────────────────────────────

    def _current(self) -> tuple[Path, Path]:
        group = self._groups[self._idx]
        primary = Path(group.get("primary") or "")
        dup = Path(group["duplicates"][0])
        return primary, dup

    def _action_delete(self) -> None:
        primary, dup = self._current()
        reply = QMessageBox.question(
            self, "Confirm Delete",
            f"Permanently delete:\n{dup}\n\nThis cannot be undone.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        try:
            dup.unlink()
            self._normalizer.update_index(
                str(dup.resolve()),
                {"duplicate_status": "deleted", "last_action": "delete_duplicate"},
            )
            self.resolved.emit("deleted", str(primary), str(dup))
        except OSError as exc:
            QMessageBox.warning(self, "Error", str(exc))
        self._advance()

    def _action_keep_newest(self) -> None:
        primary, dup = self._current()
        try:
            kept = self._cabinet.delete_duplicate_keep_newest(primary, dup)
            self.resolved.emit("keep_newest", str(kept), str(primary if kept != primary else dup))
        except Exception as exc:
            QMessageBox.warning(self, "Error", str(exc))
        self._advance()

    def _action_rename(self) -> None:
        primary, dup = self._current()
        dialog = _RenameDialog(dup, parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        new_name = dialog.new_name()
        if not new_name:
            return
        new_path = dup.parent / new_name
        try:
            dup.rename(new_path)
            self._normalizer.update_index(
                str(dup.resolve()),
                {
                    "duplicate_status": "renamed",
                    "last_action": "rename",
                    "file_name": new_name,
                    "file_path": str(new_path.resolve()),
                },
            )
            self.resolved.emit("renamed", str(primary), str(new_path))
        except OSError as exc:
            QMessageBox.warning(self, "Error", str(exc))
        self._advance()

    def _action_zip(self) -> None:
        primary, dup = self._current()
        label = f"duplicates_{primary.stem}"
        try:
            zip_path = self._cabinet.zip_and_file([primary, dup], label=label, move=False)
            self.resolved.emit("zip_and_file", str(primary), str(dup))
            QMessageBox.information(
                self, "Archived",
                f"Both files archived to:\n{zip_path}\n\nOriginals kept in place."
            )
        except Exception as exc:
            QMessageBox.warning(self, "Error", str(exc))
        self._advance()

    def _action_skip(self) -> None:
        self.resolved.emit("skipped", *[str(p) for p in self._current()])
        self._advance()


# ── Helper widgets ─────────────────────────────────────────────────────────

def _file_card(role: str, path: Path) -> "QFrame":
    card = QFrame()
    card.setObjectName("card")
    layout = QVBoxLayout(card)
    layout.setContentsMargins(12, 8, 12, 8)
    layout.setSpacing(4)

    role_lbl = QLabel(role)
    role_lbl.setStyleSheet(
        f"color: {'#00E0FF' if 'PRIMARY' in role else '#FFD600'}; "
        "font-weight: bold; font-size: 11px;"
    )
    layout.addWidget(role_lbl)

    name_lbl = QLabel(path.name)
    name_lbl.setStyleSheet("font-size: 13px; font-weight: bold;")
    layout.addWidget(name_lbl)

    path_lbl = QLabel(str(path))
    path_lbl.setStyleSheet("color: rgba(255,255,255,0.55); font-size: 10px;")
    path_lbl.setWordWrap(True)
    layout.addWidget(path_lbl)

    # File stats
    try:
        st = path.stat()
        import datetime as dt
        size = _human_size(st.st_size)
        mtime = dt.datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S")
        stats_lbl = QLabel(f"Size: {size}   Modified: {mtime}")
        stats_lbl.setStyleSheet("color: rgba(255,255,255,0.4); font-size: 10px;")
        layout.addWidget(stats_lbl)
    except OSError:
        layout.addWidget(QLabel("(file not accessible)"))

    # Open button
    if _PYQT6_AVAILABLE:
        open_btn = QPushButton("Open location")
        open_btn.setFixedWidth(120)
        p = path  # capture
        open_btn.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(p.parent)))
        )
        layout.addWidget(open_btn)

    return card


class _RenameDialog(QDialog if _PYQT6_AVAILABLE else object):
    def __init__(self, path: Path, parent=None) -> None:
        if not _PYQT6_AVAILABLE:
            return
        super().__init__(parent)
        self.setWindowTitle("Rename Duplicate")
        self.setFixedWidth(420)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(f"Rename: {path.name}"))
        self._edit = QLineEdit(path.name)
        layout.addWidget(self._edit)
        bb = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        layout.addWidget(bb)

    def new_name(self) -> str:
        return self._edit.text().strip() if _PYQT6_AVAILABLE else ""


def _human_size(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


def run_duplicate_review(
    groups: list[dict],
    cabinet: "CabinetManager",
    normalizer: "MetadataNormalizer",
    config: "BSFCConfig",
    parent=None,
) -> None:
    """Convenience launcher — create and exec the dialog."""
    if not _PYQT6_AVAILABLE or not groups:
        return
    dlg = DuplicateReviewDialog(groups, cabinet, normalizer, config, parent=parent)
    dlg.exec()
