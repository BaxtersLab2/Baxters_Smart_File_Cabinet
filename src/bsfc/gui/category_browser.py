"""Category Browser — tree view of files by category, sorted oldest → newest."""

from __future__ import annotations

import datetime
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from bsfc.config import BSFCConfig
    from bsfc.metadata_normalizer import MetadataNormalizer

try:
    from PyQt6.QtCore import Qt, QSortFilterProxyModel, QTimer
    from PyQt6.QtWidgets import (
        QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
        QTreeWidget, QTreeWidgetItem, QLineEdit, QComboBox,
        QSplitter, QTextEdit, QWidget, QSizePolicy,
    )
    from PyQt6.QtGui import QFont, QDesktopServices, QBrush, QColor
    from PyQt6.QtCore import QUrl
    _PYQT6_AVAILABLE = True
except ImportError:
    _PYQT6_AVAILABLE = False

ACCENT = "#00E0FF"

_TYPE_ICONS = {
    "audio":    "♪",
    "image":    "🖼",
    "video":    "▶",
    "document": "📄",
    "code":     "</>",
    "other":    "•",
}

_STYLESHEET = """
QDialog {
    background: #1E1E28;
    color: white;
    font-family: "Inter", system-ui, sans-serif;
}
QLabel { color: white; }
QLineEdit, QComboBox {
    background: rgba(255,255,255,0.06);
    border: 1px solid rgba(255,255,255,0.15);
    border-radius: 4px;
    color: white;
    padding: 4px 8px;
    min-height: 26px;
}
QPushButton {
    background: rgba(255,255,255,0.08);
    border: 1px solid rgba(255,255,255,0.12);
    border-radius: 4px;
    color: white;
    padding: 4px 10px;
    min-height: 28px;
}
QPushButton:hover { background: rgba(0,224,255,0.15); }
QTreeWidget {
    background: #16161F;
    border: 1px solid rgba(255,255,255,0.1);
    border-radius: 4px;
    color: white;
    font-size: 12px;
}
QTreeWidget::item:selected {
    background: rgba(0,224,255,0.18);
}
QTreeWidget::item:hover {
    background: rgba(255,255,255,0.06);
}
QTextEdit {
    background: #16161F;
    border: 1px solid rgba(255,255,255,0.1);
    border-radius: 4px;
    color: rgba(255,255,255,0.8);
    font-size: 11px;
    font-family: "Consolas", monospace;
}
"""


class CategoryBrowserDialog(QDialog if _PYQT6_AVAILABLE else object):
    """
    Resizable dialog showing all indexed files organised by:
        Category (file_type)
          └─ Sub-category (instrument/genre/subject/topic/language…)
               └─ Files sorted oldest → newest (by timestamp or mtime)

    Features:
      • Live search filter across filename + tags + path
      • Type filter combo
      • Click a file → shows metadata detail in right pane
      • Double-click a file → opens folder in OS file manager
      • Refresh button to reload from CSV
    """

    def __init__(
        self,
        config: "BSFCConfig",
        normalizer: "MetadataNormalizer",
        parent=None,
    ) -> None:
        if not _PYQT6_AVAILABLE:
            return
        super().__init__(parent)
        self._config     = config
        self._normalizer = normalizer
        self._all_rows: list[dict] = []

        self.setWindowTitle("File Cabinet — Category Browser")
        self.setMinimumSize(900, 620)
        self.setStyleSheet(_STYLESHEET)

        root = QVBoxLayout(self)
        root.setSpacing(8)
        root.setContentsMargins(12, 12, 12, 12)

        # ── Toolbar ────────────────────────────────────────────────────────
        toolbar = QHBoxLayout()
        toolbar.setSpacing(6)

        self._search = QLineEdit()
        self._search.setPlaceholderText("Search filename, tags, path…")
        self._search.textChanged.connect(self._apply_filter)
        toolbar.addWidget(self._search, 3)

        self._type_filter = QComboBox()
        self._type_filter.addItems(["All Types", "audio", "image", "video",
                                    "document", "code", "other"])
        self._type_filter.currentTextChanged.connect(self._apply_filter)
        toolbar.addWidget(self._type_filter, 1)

        refresh_btn = QPushButton("⟳ Refresh")
        refresh_btn.clicked.connect(self._load_data)
        toolbar.addWidget(refresh_btn)

        close_btn = QPushButton("Close")
        close_btn.clicked.connect(self.accept)
        toolbar.addWidget(close_btn)

        root.addLayout(toolbar)

        # ── Summary label ──────────────────────────────────────────────────
        self._summary_lbl = QLabel("Loading…")
        self._summary_lbl.setStyleSheet(f"color: {ACCENT}; font-size: 11px;")
        root.addWidget(self._summary_lbl)

        # ── Splitter: tree | detail ────────────────────────────────────────
        splitter = QSplitter(Qt.Orientation.Horizontal)

        self._tree = QTreeWidget()
        self._tree.setHeaderLabels(["File / Category", "Type", "Date", "Size", "Tags"])
        self._tree.setColumnWidth(0, 260)
        self._tree.setColumnWidth(1, 70)
        self._tree.setColumnWidth(2, 130)
        self._tree.setColumnWidth(3, 80)
        self._tree.setColumnWidth(4, 160)
        self._tree.setSortingEnabled(False)
        self._tree.itemClicked.connect(self._on_item_click)
        self._tree.itemDoubleClicked.connect(self._on_item_double_click)
        splitter.addWidget(self._tree)

        self._detail = QTextEdit()
        self._detail.setReadOnly(True)
        self._detail.setMaximumWidth(320)
        self._detail.setMinimumWidth(220)
        splitter.addWidget(self._detail)
        splitter.setSizes([580, 280])

        root.addWidget(splitter)

        self._load_data()

    # ── Data loading ───────────────────────────────────────────────────────

    def _load_data(self) -> None:
        self._all_rows = self._normalizer.load_index()
        self._apply_filter()

    def _apply_filter(self) -> None:
        query = self._search.text().strip().lower()
        type_sel = self._type_filter.currentText()

        rows = self._all_rows
        if type_sel != "All Types":
            rows = [r for r in rows if (r.get("file_type") or "other") == type_sel]
        if query:
            rows = [r for r in rows if _row_matches(r, query)]

        self._populate_tree(rows)

    def _populate_tree(self, rows: list[dict]) -> None:
        self._tree.clear()
        self._detail.clear()

        # Group by file_type → sub_category
        groups: dict[str, dict[str, list[dict]]] = {}
        for row in rows:
            ft = row.get("file_type") or "other"
            sub = _sub_category(row, ft)
            groups.setdefault(ft, {}).setdefault(sub, []).append(row)

        total_files = 0
        for ft in sorted(groups):
            icon = _TYPE_ICONS.get(ft, "•")
            sub_map = groups[ft]
            ft_count = sum(len(v) for v in sub_map.values())
            total_files += ft_count

            # Top-level type node
            type_item = QTreeWidgetItem([f"{icon}  {ft.upper()}", "", "", "", f"{ft_count} files"])
            type_item.setForeground(0, QBrush(QColor(ACCENT)))
            f = type_item.font(0)
            f.setBold(True)
            type_item.setFont(0, f)
            type_item.setData(0, Qt.ItemDataRole.UserRole, None)
            self._tree.addTopLevelItem(type_item)

            for sub in sorted(sub_map):
                sub_rows = sorted(sub_map[sub], key=_sort_key)
                sub_item = QTreeWidgetItem(type_item, [f"  {sub}", "", "", "", f"{len(sub_rows)} files"])
                sub_item.setForeground(0, QBrush(QColor("#A0A8C0")))
                sub_item.setData(0, Qt.ItemDataRole.UserRole, None)

                for row in sub_rows:
                    name = row.get("file_name") or Path(row.get("file_path", "?")).name
                    ts   = row.get("timestamp") or ""
                    sz   = _human_size(int(row.get("file_size_bytes") or row.get("file_size") or 0))
                    tags = row.get("tags") or ""
                    if isinstance(tags, list):
                        tags = ", ".join(tags)

                    file_item = QTreeWidgetItem(sub_item, [f"    {name}", ft, ts[:10], sz, tags])
                    file_item.setData(0, Qt.ItemDataRole.UserRole, row)

                    # Highlight cabinet-filed rows
                    if row.get("cabinet_location", "").strip():
                        file_item.setForeground(0, QBrush(QColor("#FFD600")))

                sub_item.setExpanded(False)
            type_item.setExpanded(True)

        self._summary_lbl.setText(
            f"Showing {total_files} files across {len(groups)} categories  "
            f"({'filtered' if self._search.text() or self._type_filter.currentText() != 'All Types' else 'all'})"
        )

    # ── Item interaction ───────────────────────────────────────────────────

    def _on_item_click(self, item: "QTreeWidgetItem", col: int) -> None:
        row = item.data(0, Qt.ItemDataRole.UserRole)
        if not row:
            self._detail.clear()
            return
        self._detail.setPlainText(_format_detail(row))

    def _on_item_double_click(self, item: "QTreeWidgetItem", col: int) -> None:
        row = item.data(0, Qt.ItemDataRole.UserRole)
        if not row:
            item.setExpanded(not item.isExpanded())
            return
        fp = Path(row.get("file_path", ""))
        if fp.parent.exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(fp.parent)))


# ── Helpers ────────────────────────────────────────────────────────────────

def _sub_category(row: dict, ft: str) -> str:
    """Derive a meaningful sub-category string from metadata."""
    if ft == "audio":
        parts = [row.get("instrument"), row.get("genre")]
    elif ft == "image":
        subjects = row.get("subjects") or ""
        if isinstance(subjects, list):
            subjects = subjects[0] if subjects else ""
        parts = [subjects]
    elif ft == "video":
        tags = row.get("tags") or []
        if isinstance(tags, list):
            parts = [tags[0]] if tags else []
        else:
            parts = [tags.split(",")[0]] if tags else []
    elif ft == "document":
        parts = [row.get("topic")]
    elif ft == "code":
        parts = [row.get("language")]
    else:
        parts = []

    parts = [p for p in parts if p and str(p).strip()]
    return parts[0] if parts else "general"


def _sort_key(row: dict):
    """Sort rows oldest→newest by timestamp, falling back to file_path."""
    ts = row.get("timestamp") or ""
    try:
        return datetime.datetime.fromisoformat(ts)
    except (ValueError, TypeError):
        pass
    fp = row.get("file_path", "")
    try:
        return datetime.datetime.fromtimestamp(Path(fp).stat().st_mtime)
    except OSError:
        return datetime.datetime.min


def _row_matches(row: dict, query: str) -> bool:
    name = (row.get("file_name") or Path(row.get("file_path", "")).name).lower()
    path = (row.get("file_path") or "").lower()
    tags = str(row.get("tags") or "").lower()
    return query in name or query in path or query in tags


def _format_detail(row: dict) -> str:
    lines = []
    for k, v in row.items():
        if v and str(v).strip():
            lines.append(f"{k}:\n  {v}\n")
    return "\n".join(lines) if lines else "(no metadata)"


def _human_size(n: int) -> str:
    if n == 0:
        return "—"
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


def open_category_browser(
    config: "BSFCConfig",
    normalizer: "MetadataNormalizer",
    parent=None,
) -> None:
    """Convenience launcher."""
    if not _PYQT6_AVAILABLE:
        return
    dlg = CategoryBrowserDialog(config, normalizer, parent=parent)
    dlg.exec()
