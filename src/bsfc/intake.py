"""Intake Blaster — file classification and routing (D-1)."""

from __future__ import annotations

from pathlib import Path

from bsfc.config import BSFCConfig, FILE_TYPES
from bsfc.errors import IntakeError
from bsfc.logger import BSFCLogger


class IntakeBlaster:
    """Classifies files by extension and routes them to the correct loader."""

    def __init__(self, config: BSFCConfig, logger: BSFCLogger) -> None:
        self._config = config
        self._logger = logger

        # Build reverse lookup: extension → category
        self._ext_map: dict[str, str] = {}
        for category, extensions in FILE_TYPES.items():
            for ext in extensions:
                self._ext_map[ext.lower()] = category

    def classify(self, file_path: Path) -> str:
        """Return file category string. Raises IntakeError if path is missing."""
        if not file_path.exists():
            raise IntakeError(str(file_path), "File does not exist")
        ext = file_path.suffix.lower().lstrip(".")
        result = self._ext_map.get(ext, "other")
        self._logger.log_action("intake", "classify", str(file_path), f"type={result}")
        return result

    def classify_batch(self, file_paths: list[Path]) -> dict[str, list[Path]]:
        """Classify all files. Returns dict keyed by category."""
        grouped: dict[str, list[Path]] = {
            "audio": [], "image": [], "video": [],
            "document": [], "code": [], "other": [],
        }
        for fp in file_paths:
            try:
                category = self.classify(fp)
            except IntakeError:
                category = "other"
            grouped[category].append(fp)
        return grouped

    def scan(self, directory: Path) -> list[dict]:
        """
        Scan a directory and return a list of FileEntry-like dicts.
        Each dict has: path, media_type, size, mtime.
        Non-existent directories return empty list.
        """
        if not directory.exists():
            return []
        entries = []
        for fp in directory.iterdir():
            if fp.is_file():
                try:
                    category = self.classify(fp)
                    stat = fp.stat()
                    entries.append({
                        "path": fp,
                        "media_type": category,
                        "size": stat.st_size,
                        "mtime": stat.st_mtime,
                    })
                except IntakeError:
                    pass
        return entries

    @staticmethod
    def route(file_type: str) -> str:
        """Return loader name for the given file type."""
        mapping = {
            "audio": "audio_loader",
            "image": "image_loader",
            "video": "video_loader",
            "document": "document_loader",
            "code": "document_loader",
            "other": "junk_filter",
        }
        return mapping.get(file_type, "junk_filter")
