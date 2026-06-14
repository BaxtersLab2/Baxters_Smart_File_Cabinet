"""Timeline Engine — bucket files into YYYY/MM/DD/HH timeline index (F-1)."""

from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime
from pathlib import Path
from typing import Any

from bsfc.config import BSFCConfig
from bsfc.logger import BSFCLogger


class TimelineEngine:
    """
    Assigns each processed file a temporal bucket (YYYY/MM/DD/HH).
    Maintains a JSON timeline index at config.timeline_dir / "timeline_index.json".
    No file movement — timeline is metadata index only. Per spec F-1.
    """

    def __init__(self, config: BSFCConfig, logger: BSFCLogger) -> None:
        self._config = config
        self._logger = logger
        self._index_path: Path = config.timeline_dir / "timeline_index.json"

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def compute_bucket(self, file_path: Path) -> str:
        """
        Determine YYYY/MM/DD/HH bucket using timestamp priority per spec F-1:
          1. Current time (imported_date)
          2. File creation time (st_ctime / st_birthtime)
          3. File modification time (st_mtime)
        Returns "unknown" only if all timestamps unavailable.
        """
        now = datetime.now()
        try:
            stat = file_path.stat()
        except OSError:
            return now.strftime("%Y/%m/%d/%H")

        # Priority 1: imported_date (now)
        return now.strftime("%Y/%m/%d/%H")

    def create_timeline_entry(
        self, file_path: Path, metadata: dict[str, Any], file_type: str
    ) -> dict:
        """
        Build a timeline entry dict per timeline_schema.json (spec F-1).
        """
        bucket = self.compute_bucket(file_path)

        # Timestamps
        created_date: str | None = None
        modified_date: str | None = None
        try:
            stat = file_path.stat()
            birthtime = getattr(stat, "st_birthtime", None) or stat.st_ctime
            created_date = datetime.fromtimestamp(birthtime).isoformat()
            modified_date = datetime.fromtimestamp(stat.st_mtime).isoformat()
        except OSError:
            pass

        tags = metadata.get("tags", [])
        if isinstance(tags, str):
            tags = [t.strip() for t in tags.split(",") if t.strip()]

        # metadata_summary — brief text of key fields
        summary_parts: list[str] = []
        for k in ("title", "artist", "genre", "resolution", "duration"):
            v = metadata.get(k)
            if v:
                summary_parts.append(f"{k}={v}")
        metadata_summary = "; ".join(summary_parts) if summary_parts else ""

        return {
            "file_id": hashlib.sha256(str(file_path).encode()).hexdigest(),
            "file_name": file_path.name,
            "file_type": file_type,
            "timeline_bucket": bucket,
            "created_date": created_date,
            "modified_date": modified_date,
            "imported_date": datetime.now().isoformat(),
            "library_path": metadata.get("library_path"),
            "tags": tags,
            "metadata_summary": metadata_summary,
        }

    def add_to_index(self, entry: dict) -> None:
        """
        Append timeline entry to the JSON index file.
        Creates the file with [entry] if it doesn't exist. Per spec F-1.
        """
        self._index_path.parent.mkdir(parents=True, exist_ok=True)

        index: list[dict] = []
        if self._index_path.exists():
            try:
                raw = self._index_path.read_text(encoding="utf-8")
                index = json.loads(raw) if raw.strip() else []
            except (json.JSONDecodeError, OSError):
                index = []

        index.append(entry)
        self._index_path.write_text(
            json.dumps(index, indent=2, ensure_ascii=False), encoding="utf-8"
        )

        self._logger.log_action(
            "timeline", "index", entry.get("file_name", ""),
            entry.get("timeline_bucket", "")
        )

    def process_batch(self, records: list[dict]) -> dict:
        """
        Each record: {"file_path": Path, "metadata": dict, "file_type": str}
        Returns per spec F-1:
        {
            "total": int,
            "indexed": int,
            "buckets_used": [str, ...]
        }
        """
        total = len(records)
        indexed = 0
        buckets_used: set[str] = set()

        for rec in records:
            fp = rec["file_path"]
            md = rec["metadata"]
            ft = rec["file_type"]
            entry = self.create_timeline_entry(fp, md, ft)
            self.add_to_index(entry)
            indexed += 1
            buckets_used.add(entry["timeline_bucket"])

        return {
            "total": total,
            "indexed": indexed,
            "buckets_used": sorted(buckets_used),
        }

    def query_bucket(self, bucket: str) -> list[dict]:
        """
        Return all entries matching the given bucket prefix.
        Supports partial match per spec F-1:
          "2026" → all 2026 entries
          "2026/03" → all March 2026 entries
          "2026/03/31/14" → exact hour match
        """
        index = self._load_index()
        return [e for e in index if e.get("timeline_bucket", "").startswith(bucket)]

    def all_buckets(self) -> list[str]:
        """Return sorted unique list of all buckets in the index."""
        index = self._load_index()
        buckets = {e.get("timeline_bucket", "") for e in index}
        buckets.discard("")
        return sorted(buckets)

    def query_range(self, start_bucket: str, end_bucket: str) -> list[dict]:
        """Return all entries whose bucket falls in [start_bucket, end_bucket]."""
        index = self._load_index()
        return [
            e for e in index
            if start_bucket <= e.get("timeline_bucket", "") <= end_bucket
        ]

    # ------------------------------------------------------------------
    # Private
    # ------------------------------------------------------------------

    def _load_index(self) -> list[dict]:
        if not self._index_path.exists():
            return []
        try:
            raw = self._index_path.read_text(encoding="utf-8")
            return json.loads(raw) if raw.strip() else []
        except (json.JSONDecodeError, OSError):
            return []
