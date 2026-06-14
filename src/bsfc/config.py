"""Configuration constants and BSFCConfig class for Baxters Smart File Cabinet."""

from __future__ import annotations

import os
from pathlib import Path

# ---------------------------------------------------------------------------
# Constants (C-1)
# ---------------------------------------------------------------------------

VERSION = "1.0.0"
APP_NAME = "Baxters Smart File Cabinet"

FILE_TYPES: dict[str, list[str]] = {
    "audio": ["wav", "mp3", "flac", "aac", "ogg", "m4a"],
    "image": ["jpg", "jpeg", "png", "gif", "bmp", "tiff", "webp", "svg"],
    "video": ["mp4", "avi", "mkv", "mov", "wmv", "flv", "webm"],
    "document": ["txt", "pdf", "doc", "docx", "rtf", "odt", "md"],
    "code": ["py", "js", "java", "cpp", "c", "html", "css", "php", "rb", "go", "rs", "ts"],
}

# Temp/scratch files (junk rule 2 "temporary"). Broken-download markers
# (.crdownload/.part/.download/.partial) are intentionally NOT here — they are
# handled by the dedicated "broken_download" rule (rule 3) in junk_filter.
JUNK_EXTENSIONS: set[str] = {
    ".tmp", ".temp", ".cache",
}

# Broken / incomplete download markers (junk rule 3 "broken_download").
BROKEN_DOWNLOAD_EXTENSIONS: set[str] = {
    ".crdownload", ".part", ".download", ".partial",
}

JUNK_FILENAMES: set[str] = {
    "Desktop.ini", "Thumbs.db", ".DS_Store", "Icon\r",
}

JUNK_THUMBNAIL_KEYWORDS: set[str] = {
    "thumb", "thumbnail", "preview", "small", "tiny",
}

JUNK_THUMBNAIL_MAX_BYTES: int = 50 * 1024  # 50 KB

DUPLICATE_NAME_SIMILARITY_THRESHOLD: float = 0.85

LOG_MAX_BYTES: int = 10 * 1024 * 1024  # 10 MB

COMFYUI_DEFAULT_HOST: str = "127.0.0.1"
COMFYUI_DEFAULT_PORT: int = 8188
COMFYUI_TIMEOUT_SECONDS: int = 30

LOADER_VERSION: str = "1.0.0"

TIMESTAMP_FORMAT: str = "%Y-%m-%d %H:%M:%S"


# ---------------------------------------------------------------------------
# BSFCConfig (C-2)
# ---------------------------------------------------------------------------

class BSFCConfig:
    """Runtime configuration. Created once at startup. All paths are pathlib.Path."""

    def __init__(self, project_root: Path) -> None:
        self.project_root = Path(project_root).resolve()

        # Env var overrides
        self.comfyui_host: str = os.environ.get("BSFC_COMFYUI_HOST", COMFYUI_DEFAULT_HOST)
        self.comfyui_port: int = int(os.environ.get("BSFC_COMFYUI_PORT", str(COMFYUI_DEFAULT_PORT)))
        self.poll_interval_seconds: int = 30

    # ── Spec / runtime directories ──────────────────────────────────────────

    @property
    def system_dir(self) -> Path:
        return self.project_root / "0_system"

    @property
    def intake_dir(self) -> Path:
        return self.project_root / "1_intake"

    @property
    def loaders_dir(self) -> Path:
        return self.project_root / "2_loaders"

    @property
    def renaming_dir(self) -> Path:
        return self.project_root / "2_renaming"

    @property
    def metadata_dir(self) -> Path:
        return self.project_root / "3_metadata"

    @property
    def json_schema_dir(self) -> Path:
        return self.metadata_dir / "json_schema"

    @property
    def duplicate_dir(self) -> Path:
        return self.project_root / "4_duplicate_resolver"

    @property
    def duplicate_quarantine(self) -> Path:
        return self.duplicate_dir / "quarantine"

    @property
    def junk_dir(self) -> Path:
        return self.project_root / "5_junk_filter"

    @property
    def junk_quarantine(self) -> Path:
        return self.junk_dir / "quarantine"

    @property
    def library_dir(self) -> Path:
        return self.project_root / "6_library_scope"

    @property
    def timeline_dir(self) -> Path:
        return self.project_root / "7_timeline"

    @property
    def timeline_buckets(self) -> Path:
        return self.timeline_dir / "buckets"

    @property
    def logs_dir(self) -> Path:
        return self.project_root / "8_logs"

    # ── Loader output directories ────────────────────────────────────────────

    @property
    def loader_output_audio(self) -> Path:
        return self.loaders_dir / "output" / "audio"

    @property
    def loader_output_image(self) -> Path:
        return self.loaders_dir / "output" / "image"

    @property
    def loader_output_video(self) -> Path:
        return self.loaders_dir / "output" / "video"

    @property
    def loader_output_document(self) -> Path:
        return self.loaders_dir / "output" / "document"

    @property
    def keyframes_dir(self) -> Path:
        return self.loaders_dir / "output" / "video" / "keyframes"

    # ── State files ──────────────────────────────────────────────────────────

    @property
    def system_state_file(self) -> Path:
        return self.system_dir / "system_state.txt"

    # ── Convenience aliases ────────────────────────────────────────────────

    @property
    def quarantine_dir(self) -> Path:
        """General-purpose quarantine alias (points to junk quarantine)."""
        return self.junk_quarantine

    @property
    def action_log_path(self) -> Path:
        return self.actions_log

    @property
    def error_log_path(self) -> Path:
        return self.errors_log

    @property
    def schedule_rules_file(self) -> Path:
        return self.system_dir / "schedule_rules.txt"

    # ── Log files ────────────────────────────────────────────────────────────

    @property
    def actions_log(self) -> Path:
        return self.logs_dir / "actions.log"

    @property
    def errors_log(self) -> Path:
        return self.logs_dir / "errors.log"

    @property
    def audit_log(self) -> Path:
        return self.logs_dir / "audit.log"

    # ── Spreadsheet index ────────────────────────────────────────────────────

    @property
    def spreadsheet_index(self) -> Path:
        return self.metadata_dir / "index.csv"

    # ── Cabinet ──────────────────────────────────────────────────────────────

    @property
    def cabinet_dir(self) -> Path:
        # Honour env-var override first (useful for non-standard Desktop paths)
        env = os.environ.get("BSFC_CABINET_DIR")
        if env:
            return Path(env).expanduser().resolve()
        # Default: ~/Desktop/file cabinet  — matches every machine Baxter owns
        return Path.home() / "Desktop" / "file cabinet"

    @property
    def ods_export_path(self) -> Path:
        # ODS lives inside the cabinet itself so it travels with the files
        return self.cabinet_dir / "index.ods"

    # ── Misc ─────────────────────────────────────────────────────────────────

    @property
    def watched_dir(self) -> Path:
        return self.intake_dir

    @property
    def status_file_path(self) -> Path:
        return self.system_dir / "status.json"

    # ── Methods ──────────────────────────────────────────────────────────────

    def validate(self) -> list[str]:
        """Return list of missing required directories (empty = all OK)."""
        required = [
            self.system_dir,
            self.intake_dir,
            self.loaders_dir,
            self.metadata_dir,
            self.duplicate_dir,
            self.junk_dir,
            self.library_dir,
            self.timeline_dir,
            self.logs_dir,
        ]
        return [str(p) for p in required if not p.exists()]

    def ensure_directories(self) -> None:
        """Create any missing directories. Safe to call multiple times."""
        dirs = [
            self.system_dir,
            self.intake_dir,
            self.metadata_dir,
            self.json_schema_dir,
            self.duplicate_quarantine,
            self.junk_quarantine,
            self.library_dir,
            self.timeline_dir,
            self.timeline_buckets,
            self.logs_dir,
            self.loader_output_audio,
            self.loader_output_image,
            self.loader_output_video,
            self.loader_output_document,
            self.keyframes_dir,
            self.cabinet_dir,
        ]
        for d in dirs:
            d.mkdir(parents=True, exist_ok=True)
