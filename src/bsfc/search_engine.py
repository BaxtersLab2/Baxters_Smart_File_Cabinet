"""Search Engine — tag-based search over indexed metadata (F-2)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from bsfc.config import BSFCConfig
from bsfc.logger import BSFCLogger


class SearchEngine:
    """
    Tag-based search across indexed metadata. v1.0 implements Tier 1 only
    (tag matching). Output format includes v2.0 placeholder fields
    (matched_scene, matched_action). Per spec F-2.
    """

    def __init__(self, config: BSFCConfig, logger: BSFCLogger) -> None:
        self._config = config
        self._logger = logger
        self._records: list[dict] = []
        self._loaded = False

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def load_index(self) -> list[dict]:
        """
        Load all metadata JSON files from all loader output directories
        per spec F-2. Caches in memory. Returns the loaded records.
        """
        self._records = []
        output_dirs = [
            self._config.loader_output_audio,
            self._config.loader_output_image,
            self._config.loader_output_video,
            self._config.loader_output_document,
        ]
        for output_dir in output_dirs:
            if not output_dir.exists():
                continue
            for json_file in output_dir.glob("*.json"):
                try:
                    raw = json_file.read_text(encoding="utf-8")
                    data = json.loads(raw)
                    # Ensure tags is a list
                    tags = data.get("tags", [])
                    if isinstance(tags, str):
                        data["tags"] = [t.strip() for t in tags.split(",") if t.strip()]
                    self._records.append(data)
                except (json.JSONDecodeError, OSError):
                    continue

        self._loaded = True
        self._logger.log_info(f"SearchEngine: loaded {len(self._records)} records")
        return self._records

    def reload(self) -> None:
        """Clear cached index and reload from disk. Per spec F-2."""
        self._loaded = False
        self._records = []
        self.load_index()

    def search(self, query: str) -> dict:
        """
        Tag-match search per spec F-2.
        Returns structured dict:
        {
            "results": [{
                "file": str,
                "score": float,   # tag_match_count / len(query_terms); 1.0 = perfect
                "matched_tags": [str],
                "matched_scene": None,   # v2.0 placeholder
                "matched_action": None   # v2.0 placeholder
            }],
            "query_terms": [str],
            "search_mode": "tags"
        }
        """
        self._ensure_loaded()

        if not query.strip():
            return {"results": [], "query_terms": [], "search_mode": "tags"}

        terms = [t.lower() for t in query.split()]

        scored: list[dict] = []
        for record in self._records:
            tags_lower = [t.lower() for t in record.get("tags", [])]
            matched = [term for term in terms if term in tags_lower]
            match_count = len(matched)
            if match_count < 1:
                continue
            score = match_count / len(terms)
            scored.append({
                "file": str(record.get("file_path", "")),
                "score": score,
                "matched_tags": matched,
                "matched_scene": None,
                "matched_action": None,
            })

        # Rank by score descending
        scored.sort(key=lambda x: x["score"], reverse=True)

        return {
            "results": scored,
            "query_terms": terms,
            "search_mode": "tags",
        }

    def search_by_type(self, query: str, file_type: str) -> dict:
        """
        Same as search() but filters results to only the given file_type.
        Per spec F-2.
        """
        full = self.search(query)
        # Re-filter: need to check original records for file_type matching
        self._ensure_loaded()
        ft = file_type.lower()

        # Build a set of file paths that match the type
        type_files = set()
        for record in self._records:
            record_type = (record.get("file_type") or record.get("media_type") or "").lower()
            if record_type == ft:
                type_files.add(str(record.get("file_path", "")))

        filtered_results = [r for r in full["results"] if r["file"] in type_files]

        return {
            "results": filtered_results,
            "query_terms": full["query_terms"],
            "search_mode": "tags",
        }

    def total_count(self) -> int:
        """Return total number of indexed records."""
        self._ensure_loaded()
        return len(self._records)

    # ------------------------------------------------------------------
    # Private
    # ------------------------------------------------------------------

    def _ensure_loaded(self) -> None:
        if not self._loaded:
            self.load_index()
