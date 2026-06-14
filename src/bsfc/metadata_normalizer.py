"""Metadata Normalizer — validate, normalise, and CSV-index file metadata (E-1)."""

from __future__ import annotations

import csv
import datetime
import re
from pathlib import Path
from typing import Any

from bsfc.config import BSFCConfig, TIMESTAMP_FORMAT
from bsfc.errors import MetadataError
from bsfc.logger import BSFCLogger

# Columns written to the master CSV index (spec E-1)
CSV_COLUMNS = [
    "file_name", "file_path", "file_type", "tags", "loader_version",
    "timestamp", "duplicate_status", "junk_status", "library_path",
    "timeline_bucket", "last_action", "last_action_timestamp",
    "processing_notes", "cabinet_location", "file_size_bytes",
]

_MAX_TITLE_LEN = 255
_MAX_TAG_COUNT = 50


class MetadataNormalizer:
    """Validates, normalises, and CSV-indexes processed file metadata."""

    def __init__(self, config: BSFCConfig, logger: BSFCLogger) -> None:
        self._config = config
        self._logger = logger
        self._csv_path = config.spreadsheet_index
        self._ensure_csv_header()

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def normalize(self, metadata: dict, file_type: str = "other") -> dict:
        """
        Return a clean copy of metadata with guaranteed types and lengths.
        Per spec E-1: file_type param used for schema-aware normalisation.
        """
        out = dict(metadata)

        # Ensure file_type is set
        if not out.get("file_type"):
            out["file_type"] = file_type
        # Also keep media_type for backward compat
        if not out.get("media_type"):
            out["media_type"] = out["file_type"]

        # Title — must be non-empty string, max 255 chars
        title = str(out.get("title") or "untitled").strip()
        out["title"] = title[:_MAX_TITLE_LEN] or "untitled"

        # Tags — always a list of lowercase strings, max 50 entries
        raw_tags = out.get("tags", [])
        if isinstance(raw_tags, str):
            raw_tags = [t.strip() for t in raw_tags.split(",") if t.strip()]
        tags = [t.lower().strip() for t in raw_tags if t]
        out["tags"] = list(dict.fromkeys(tags))[:_MAX_TAG_COUNT]  # dedup, cap

        # Timestamp — parse & reformat to ISO 8601
        for ts_field in ("timestamp", "date_indexed"):
            val = out.get(ts_field)
            if val:
                out[ts_field] = _reformat_timestamp(str(val))

        # file_path — resolve to absolute path string
        fp = out.get("file_path")
        if fp:
            out["file_path"] = str(Path(fp).resolve())

        # Numerics
        out["file_size"] = _to_int(out.get("file_size"))
        out["duration_seconds"] = _to_float(out.get("duration_seconds"))
        out["width"] = _to_int(out.get("width"))
        out["height"] = _to_int(out.get("height"))
        out["word_count"] = _to_int(out.get("word_count"))

        # date_indexed: ensure present
        if not out.get("date_indexed"):
            out["date_indexed"] = datetime.datetime.now().strftime(TIMESTAMP_FORMAT)

        # Coerce file_type / media_type to known set
        valid_types = {"audio", "image", "video", "document", "code", "other"}
        if out.get("file_type") not in valid_types:
            out["file_type"] = "other"
        out["media_type"] = out["file_type"]

        # Set missing keys to null per spec
        for key in ("file_name", "loader_version", "duplicate_status",
                     "junk_status", "library_path", "timeline_bucket",
                     "last_action", "last_action_timestamp", "processing_notes",
                     "cabinet_location", "file_size_bytes"):
            if key not in out:
                out[key] = None

        return out

    def validate(self, metadata: dict, file_type: str = "other") -> tuple[bool, list[str]]:
        """
        Returns (True, []) if valid.
        Returns (False, [missing/invalid field names]) if not.
        Per spec E-1: returns tuple, does not raise.
        """
        issues: list[str] = []
        if not metadata.get("file_type") and not metadata.get("media_type"):
            issues.append("missing file_type/media_type")
        if not isinstance(metadata.get("tags"), list):
            issues.append("tags must be a list")
        if not metadata.get("file_path"):
            issues.append("missing file_path")
        return (len(issues) == 0, issues)

    def index(self, metadata: dict) -> None:
        """Append one normalised metadata record to the CSV index."""
        row = {col: "" for col in CSV_COLUMNS}
        for col in CSV_COLUMNS:
            val = metadata.get(col, "")
            if isinstance(val, list):
                val = ",".join(str(v) for v in val)
            row[col] = str(val) if val is not None else ""

        with open(self._csv_path, "a", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=CSV_COLUMNS)
            writer.writerow(row)

        self._logger.log_action(
            "metadata_normalizer", "indexed",
            metadata.get("file_path", "?"),
            f"type={metadata.get('file_type', metadata.get('media_type'))}"
        )

    def update_index(self, file_path: str, updates: dict[str, Any]) -> None:
        """
        Find row in CSV where file_path matches. Update specified columns.
        Rewrite CSV. Per spec E-1.
        """
        if not self._csv_path.exists():
            return

        rows: list[dict] = []
        updated = False
        with open(self._csv_path, newline="", encoding="utf-8") as fh:
            reader = csv.DictReader(fh)
            for row in reader:
                if row.get("file_path") == file_path and not updated:
                    for k, v in updates.items():
                        if k in CSV_COLUMNS:
                            row[k] = str(v) if not isinstance(v, list) else ",".join(str(x) for x in v)
                    updated = True
                rows.append(row)

        with open(self._csv_path, "w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=CSV_COLUMNS)
            writer.writeheader()
            writer.writerows(rows)

    def load_index(self) -> list[dict]:
        """Return all indexed records as a list of dicts."""
        if not self._csv_path.exists():
            return []
        with open(self._csv_path, newline="", encoding="utf-8") as fh:
            reader = csv.DictReader(fh)
            rows = list(reader)
        for row in rows:
            if "tags" in row:
                row["tags"] = [t for t in row["tags"].split(",") if t]
        return rows

    def process(self, metadata: dict, file_type: str = "other") -> dict:
        """
        Convenience: normalize → validate → index → return normalized dict.
        Per spec E-1. Raises MetadataError on validation failure.
        """
        metadata = self.normalize(metadata, file_type)
        valid, issues = self.validate(metadata, file_type)
        if not valid:
            raise MetadataError(
                metadata.get("file_path", "<unknown>"),
                f"Validation failed: {issues}"
            )
        self.index(metadata)
        self._logger.log_action(
            "metadata_normalizer", "process",
            metadata.get("file_path", "?"), f"type={file_type}"
        )
        return metadata

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _ensure_csv_header(self) -> None:
        self._csv_path.parent.mkdir(parents=True, exist_ok=True)
        if not self._csv_path.exists():
            with open(self._csv_path, "w", newline="", encoding="utf-8") as fh:
                csv.DictWriter(fh, fieldnames=CSV_COLUMNS).writeheader()


# ---------------------------------------------------------------------------
# Module-level helpers
# ---------------------------------------------------------------------------

def _reformat_timestamp(value: str) -> str:
    """Try to parse and reformat a timestamp string to ISO 8601."""
    for fmt in (TIMESTAMP_FORMAT, "%Y-%m-%dT%H:%M:%S", "%Y:%m:%d %H:%M:%S",
                "%Y-%m-%d", "%Y/%m/%d %H:%M:%S"):
        try:
            return datetime.datetime.strptime(value, fmt).isoformat()
        except ValueError:
            continue
    return value  # return as-is if unparseable


def _to_int(val: Any) -> int:
    try:
        return int(float(val or 0))
    except (TypeError, ValueError):
        return 0


def _to_float(val: Any) -> float:
    try:
        return float(val or 0)
    except (TypeError, ValueError):
        return 0.0
