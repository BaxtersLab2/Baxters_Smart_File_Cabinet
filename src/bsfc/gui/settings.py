"""Panel Settings & Accessibility — user preferences and settings drawer (I-3)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from bsfc.config import BSFCConfig
from bsfc import __version__

try:
    from PyQt6.QtWidgets import (
        QWidget, QVBoxLayout, QHBoxLayout, QLabel,
        QSpinBox, QCheckBox, QPushButton, QComboBox,
        QSlider, QColorDialog,
    )
    from PyQt6.QtCore import (
        Qt, QPropertyAnimation, QByteArray, QEasingCurve, QRect,
    )
    from PyQt6.QtGui import QFont
    _PYQT6_AVAILABLE = True
except ImportError:
    _PYQT6_AVAILABLE = False


# ---------------------------------------------------------------------------
# UserPreferences — 16 fields per spec I-3
# ---------------------------------------------------------------------------

_DEFAULTS: dict[str, Any] = {
    "theme": "dark",
    "accent_override": "#00E0FF",
    "font_scale": 1.0,
    "high_contrast": False,
    "reduced_motion": False,
    "large_text": False,
    "screen_reader_labels": True,
    "always_on_top": True,
    "start_minimized": False,
    "status_refresh_seconds": 5,
    "remember_position": True,
    "remember_size": True,
    "window_x": None,
    "window_y": None,
    "window_width": 360,
    "window_height": 600,
}


class UserPreferences:
    """
    Persistent user preferences stored as JSON.
    Per spec I-3: flat JSON file at ~/.config/bsfc/user_preferences.json.
    """

    def __init__(self, path: Path | None = None) -> None:
        self._path = path or Path.home() / ".config" / "bsfc" / "user_preferences.json"
        self._data: dict[str, Any] = dict(_DEFAULTS)
        self.load()

    def get(self, key: str) -> Any:
        return self._data.get(key, _DEFAULTS.get(key))

    def set(self, key: str, value: Any) -> None:
        self._data[key] = value
        self.save()

    def reset(self) -> None:
        self._data = dict(_DEFAULTS)
        self.save()

    def save(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._path.write_text(
            json.dumps(self._data, indent=2), encoding="utf-8"
        )

    def load(self) -> None:
        if self._path.exists():
            try:
                raw = json.loads(self._path.read_text(encoding="utf-8"))
                merged = dict(_DEFAULTS)
                merged.update(raw)
                self._data = merged
            except (json.JSONDecodeError, TypeError):
                self._data = dict(_DEFAULTS)
        else:
            self._data = dict(_DEFAULTS)

    # Convenience for backward compat
    @classmethod
    def from_config(cls, config: BSFCConfig) -> "UserPreferences":
        return cls(config.project_root / "system" / "user_prefs.json")


# ---------------------------------------------------------------------------
# SettingsDrawer — right-side slide-in panel per spec I-3
# ---------------------------------------------------------------------------

if _PYQT6_AVAILABLE:

    class SettingsDrawer(QWidget):
        """
        Right-side slide-out panel. 280px wide. Slides in/out with 150ms
        horizontal animation per spec I-3.
        """

        def __init__(self, parent: QWidget, config: BSFCConfig) -> None:
            super().__init__(parent)
            self._config = config
            self._prefs = UserPreferences.from_config(config)
            self._visible = False

            self.setFixedWidth(280)
            self.setStyleSheet(
                "background: rgba(20, 20, 30, 250); border-left: 1px solid rgba(255,255,255,0.1);"
            )

            self._build_ui()
            # Start hidden off-screen
            self.move(parent.width(), 0)
            self.resize(280, parent.height())
            self.hide()

        def toggle(self) -> None:
            if self._visible:
                self._slide_out()
            else:
                self._slide_in()

        def _slide_in(self) -> None:
            self.show()
            self.raise_()
            parent = self.parentWidget()
            target_x = parent.width() - 280
            try:
                anim = QPropertyAnimation(self, QByteArray(b"geometry"))
                anim.setDuration(150)
                anim.setStartValue(QRect(parent.width(), 0, 280, parent.height()))
                anim.setEndValue(QRect(target_x, 0, 280, parent.height()))
                anim.setEasingCurve(QEasingCurve.Type.OutCubic)
                anim.start()
                self._anim = anim
            except Exception:
                self.move(target_x, 0)
            self._visible = True

        def _slide_out(self) -> None:
            parent = self.parentWidget()
            try:
                anim = QPropertyAnimation(self, QByteArray(b"geometry"))
                anim.setDuration(150)
                anim.setStartValue(self.geometry())
                anim.setEndValue(QRect(parent.width(), 0, 280, parent.height()))
                anim.setEasingCurve(QEasingCurve.Type.InCubic)
                anim.finished.connect(self.hide)
                anim.start()
                self._anim = anim
            except Exception:
                self.hide()
            self._visible = False

        def _build_ui(self) -> None:
            layout = QVBoxLayout(self)
            layout.setSpacing(8)
            layout.setContentsMargins(12, 12, 12, 12)

            # --- Appearance ---
            layout.addWidget(self._header("Appearance"))

            theme_row = QHBoxLayout()
            theme_row.addWidget(QLabel("Theme:"))
            self._theme_combo = QComboBox()
            self._theme_combo.addItems(["Dark (Default)", "Light", "System"])
            self._theme_combo.setCurrentText(
                {"dark": "Dark (Default)", "light": "Light", "system": "System"}.get(
                    self._prefs.get("theme"), "Dark (Default)"
                )
            )
            self._theme_combo.currentTextChanged.connect(self._on_theme)
            theme_row.addWidget(self._theme_combo)
            layout.addLayout(theme_row)

            accent_row = QHBoxLayout()
            accent_row.addWidget(QLabel("Accent:"))
            self._accent_btn = QPushButton(self._prefs.get("accent_override") or "#00E0FF")
            self._accent_btn.clicked.connect(self._pick_color)
            accent_row.addWidget(self._accent_btn)
            layout.addLayout(accent_row)

            scale_row = QHBoxLayout()
            scale_row.addWidget(QLabel("Font Scale:"))
            self._scale_slider = QSlider(Qt.Orientation.Horizontal)
            self._scale_slider.setRange(8, 20)  # represents 0.8 – 2.0
            self._scale_slider.setValue(int(self._prefs.get("font_scale") * 10))
            self._scale_slider.valueChanged.connect(
                lambda v: self._prefs.set("font_scale", v / 10.0)
            )
            scale_row.addWidget(self._scale_slider)
            layout.addLayout(scale_row)

            # --- Accessibility ---
            layout.addWidget(self._header("Accessibility"))

            for label, key in [
                ("High Contrast", "high_contrast"),
                ("Reduced Motion", "reduced_motion"),
                ("Large Text", "large_text"),
                ("Screen Reader Labels", "screen_reader_labels"),
            ]:
                cb = QCheckBox(label)
                cb.setChecked(bool(self._prefs.get(key)))
                cb.toggled.connect(lambda checked, k=key: self._prefs.set(k, checked))
                layout.addWidget(cb)

            # --- Behavior ---
            layout.addWidget(self._header("Behavior"))

            aot_cb = QCheckBox("Always on Top")
            aot_cb.setChecked(bool(self._prefs.get("always_on_top")))
            aot_cb.toggled.connect(lambda c: self._prefs.set("always_on_top", c))
            layout.addWidget(aot_cb)

            min_cb = QCheckBox("Start Minimized")
            min_cb.setChecked(bool(self._prefs.get("start_minimized")))
            min_cb.toggled.connect(lambda c: self._prefs.set("start_minimized", c))
            layout.addWidget(min_cb)

            refresh_row = QHBoxLayout()
            refresh_row.addWidget(QLabel("Status Refresh (sec):"))
            refresh_spin = QSpinBox()
            refresh_spin.setRange(1, 60)
            refresh_spin.setValue(self._prefs.get("status_refresh_seconds") or 5)
            refresh_spin.valueChanged.connect(
                lambda v: self._prefs.set("status_refresh_seconds", v)
            )
            refresh_row.addWidget(refresh_spin)
            layout.addLayout(refresh_row)

            # --- Persistence ---
            layout.addWidget(self._header("Persistence"))

            pos_cb = QCheckBox("Remember Window Position")
            pos_cb.setChecked(bool(self._prefs.get("remember_position")))
            pos_cb.toggled.connect(lambda c: self._prefs.set("remember_position", c))
            layout.addWidget(pos_cb)

            size_cb = QCheckBox("Remember Window Size")
            size_cb.setChecked(bool(self._prefs.get("remember_size")))
            size_cb.toggled.connect(lambda c: self._prefs.set("remember_size", c))
            layout.addWidget(size_cb)

            reset_btn = QPushButton("Reset to Defaults")
            reset_btn.clicked.connect(self._reset)
            layout.addWidget(reset_btn)

            # --- About ---
            layout.addWidget(self._header("About"))
            layout.addWidget(QLabel("Baxters Smart File Cabinet"))
            layout.addWidget(QLabel(f"Version: {__version__}"))
            layout.addWidget(QLabel("Author: Baxter"))
            layout.addWidget(QLabel("License: Proprietary"))

            layout.addStretch()

        def _header(self, text: str) -> QLabel:
            lbl = QLabel(text)
            lbl.setStyleSheet("color: #00E0FF; font-weight: bold; font-size: 13px; margin-top: 8px;")
            return lbl

        def _on_theme(self, text: str) -> None:
            mapping = {
                "Dark (Default)": "dark",
                "Light": "light",
                "System": "system",
            }
            self._prefs.set("theme", mapping.get(text, "dark"))

        def _pick_color(self) -> None:
            from PyQt6.QtWidgets import QColorDialog
            from PyQt6.QtGui import QColor
            color = QColorDialog.getColor(
                QColor(self._prefs.get("accent_override") or "#00E0FF"), self
            )
            if color.isValid():
                self._prefs.set("accent_override", color.name())
                self._accent_btn.setText(color.name())

        def _reset(self) -> None:
            self._prefs.reset()

else:
    class SettingsDrawer:  # type: ignore[no-redef]
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            pass
        def toggle(self) -> None:
            pass


# ---------------------------------------------------------------------------
# Backward compat: apply_preferences
# ---------------------------------------------------------------------------

def apply_preferences(window: Any, prefs: "UserPreferences") -> None:
    """Apply font, opacity, always-on-top from a UserPreferences to a QWidget."""
    if not _PYQT6_AVAILABLE:
        return
    from PyQt6.QtCore import Qt
    from PyQt6.QtGui import QFont

    scale = prefs.get("font_scale") or 1.0
    font = QFont()
    font.setPointSize(int(11 * scale))
    window.setFont(font)

    opacity = 0.95
    window.setWindowOpacity(opacity)

    flags = window.windowFlags()
    if prefs.get("always_on_top"):
        flags |= Qt.WindowType.WindowStaysOnTopHint
    else:
        flags &= ~Qt.WindowType.WindowStaysOnTopHint
    window.setWindowFlags(flags)
