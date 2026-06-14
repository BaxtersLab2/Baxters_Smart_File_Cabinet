"""Junk Filter — 7-rule junk classification and quarantine (E-3)."""

from __future__ import annotations

import shutil
from datetime import datetime
from pathlib import Path

from bsfc.config import (
    BSFCConfig,
    BROKEN_DOWNLOAD_EXTENSIONS,
    JUNK_EXTENSIONS,
    JUNK_FILENAMES,
    JUNK_THUMBNAIL_KEYWORDS,
    JUNK_THUMBNAIL_MAX_BYTES,
    TIMESTAMP_FORMAT,
)
from bsfc.errors import QuarantineError
from bsfc.logger import BSFCLogger


class JunkFilter:
    """
    Classifies files as junk or clean using 7 rules per spec E-3:
      1. ZERO-BYTE — file size == 0
      2. TEMPORARY — extension in JUNK_EXTENSIONS OR ends with ~ OR starts with ._
      3. BROKEN DOWNLOADS — extension in {.crdownload, .part, .download}
      4. CORRUPTED MEDIA — loader_result contains "loader_error" key
      5. ORPHANED METADATA — .json where corresponding media file doesn't exist
      6. DUPLICATE THUMBNAILS — thumbnail keyword in name AND size < 50KB
      7. SYSTEM NOISE — filename in JUNK_FILENAMES
    """

    def __init__(self, config: BSFCConfig, logger: BSFCLogger) -> None:
        self._config = config
        self._logger = logger
        self._manifest_path = config.junk_quarantine / "manifest.txt"

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def is_junk(
        self, file_path: Path, loader_result: dict | None = None
    ) -> tuple[bool, str]:
        """
        Test 7 rules in order per spec E-3.
        Returns (True, rule_name) on first match, or (False, "") if clean.
        """
        name = file_path.name
        name_lower = name.lower()
        stem_lower = file_path.stem.lower()
        ext_with_dot = file_path.suffix.lower()
        ext = ext_with_dot.lstrip(".")

        # Rule 1 — ZERO-BYTE
        try:
            if file_path.stat().st_size == 0:
                return (True, "zero_byte")
        except OSError:
            pass

        # Rule 2 — TEMPORARY
        if ext_with_dot in JUNK_EXTENSIONS or ext in JUNK_EXTENSIONS:
            return (True, "temporary")
        if name.endswith("~"):
            return (True, "temporary")
        if name.startswith("._"):
            return (True, "temporary")

        # Rule 3 — BROKEN DOWNLOADS
        if ext_with_dot in BROKEN_DOWNLOAD_EXTENSIONS:
            return (True, "broken_download")

        # Rule 4 — CORRUPTED MEDIA (requires loader_result)
        if loader_result is not None and "loader_error" in loader_result:
            return (True, "corrupted_media")

        # Rule 5 — ORPHANED METADATA
        if ext_with_dot == ".json":
            # Check if corresponding media file (stem minus "_metadata") exists
            meta_stem = stem_lower
            if meta_stem.endswith("_metadata"):
                original_stem = meta_stem[: -len("_metadata")]
                parent = file_path.parent
                # Check if any file with that stem exists (any extension)
                has_media = any(
                    f.stem.lower() == original_stem and f.suffix.lower() != ".json"
                    for f in parent.iterdir()
                    if f.is_file()
                )
                if not has_media:
                    return (True, "orphaned_metadata")

        # Rule 6 — DUPLICATE THUMBNAILS
        for kw in JUNK_THUMBNAIL_KEYWORDS:
            if kw in name_lower:
                try:
                    if file_path.stat().st_size < JUNK_THUMBNAIL_MAX_BYTES:
                        return (True, "duplicate_thumbnail")
                except OSError:
                    pass
                break

        # Rule 7 — SYSTEM NOISE
        if name in JUNK_FILENAMES:
            return (True, "system_noise")

        return (False, "")

    def quarantine(self, file_path: Path, rule: str) -> Path:
        """
        Move file to config.junk_quarantine.
        Preserve name or append _v2, _v3 etc on conflict.
        Append entry to quarantine manifest.
        Per spec E-3.
        Raises QuarantineError on failure.
        """
        if not file_path.exists():
            raise QuarantineError(str(file_path), str(self._config.junk_quarantine), "Source does not exist")

        dest_dir = self._config.junk_quarantine
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / file_path.name
        n = 2
        while dest.exists():
            dest = dest_dir / f"{file_path.stem}_v{n}{file_path.suffix}"
            n += 1

        try:
            shutil.move(str(file_path), str(dest))
        except OSError as exc:
            raise QuarantineError(str(file_path), str(dest), str(exc)) from exc

        # Append to manifest (spec: plain text format)
        ts = datetime.now().strftime(TIMESTAMP_FORMAT)
        manifest_line = f"[{ts}] [{file_path}] [{rule}] [{dest}]\n"
        try:
            self._manifest_path.parent.mkdir(parents=True, exist_ok=True)
            with self._manifest_path.open("a", encoding="utf-8") as f:
                f.write(manifest_line)
        except OSError:
            pass  # manifest write failure is non-fatal

        self._logger.log_action(
            "junk_filter", "quarantine", str(file_path), rule
        )
        return dest

    def filter_batch(
        self,
        file_paths: list[Path],
        loader_results: dict[str, dict] | None = None,
    ) -> dict:
        """
        Scan all files, returns summary dict per spec E-3:
        {
            "total_scanned": int,
            "junk_found": int,
            "quarantined": [{"file": str, "rule": str, "quarantine_path": str}],
            "clean": [str, ...]
        }
        """
        loader_results = loader_results or {}
        quarantined: list[dict] = []
        clean: list[str] = []

        for fp in file_paths:
            lr = loader_results.get(str(fp))
            is_j, rule = self.is_junk(fp, lr)
            if is_j:
                try:
                    q_path = self.quarantine(fp, rule)
                    quarantined.append({
                        "file": str(fp),
                        "rule": rule,
                        "quarantine_path": str(q_path),
                    })
                except QuarantineError:
                    quarantined.append({
                        "file": str(fp),
                        "rule": rule,
                        "quarantine_path": "",
                    })
            else:
                clean.append(str(fp))

        return {
            "total_scanned": len(file_paths),
            "junk_found": len(quarantined),
            "quarantined": quarantined,
            "clean": clean,
        }
