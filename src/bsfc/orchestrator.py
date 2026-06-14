"""Orchestrator — wires all subsystems and runs the processing pipeline (H-1)."""

from __future__ import annotations

import traceback
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from bsfc.config import BSFCConfig
from bsfc.duplicate_resolver import DuplicateResolver
from bsfc.errors import BSFCError, IntakeError, LoaderError, MetadataError
from bsfc.intake import IntakeBlaster
from bsfc.junk_filter import JunkFilter
from bsfc.library_organizer import LibraryOrganizer
from bsfc.loaders import AudioLoader, DocumentLoader, ImageLoader, VideoLoader
from bsfc.loaders.base_loader import BaseLoader
from bsfc.logger import BSFCLogger
from bsfc.metadata_normalizer import MetadataNormalizer
from bsfc.search_engine import SearchEngine
from bsfc.state import SystemState
from bsfc.timeline_engine import TimelineEngine


@dataclass
class RunResult:
    """Summary of one pipeline run."""
    processed: int = 0
    duplicates: int = 0
    junk: int = 0
    errors: int = 0
    start_time: datetime = field(default_factory=datetime.now)
    end_time: datetime | None = None

    @property
    def summary(self) -> str:
        return (
            f"Processed {self.processed}, Duplicates {self.duplicates}, "
            f"Junk {self.junk}, Errors {self.errors}"
        )

    def to_dict(self) -> dict:
        return {
            "processed": self.processed,
            "duplicates": self.duplicates,
            "junk": self.junk,
            "errors": self.errors,
            "start_time": self.start_time.isoformat() if self.start_time else None,
            "end_time": self.end_time.isoformat() if self.end_time else None,
            "summary": self.summary,
        }


class Orchestrator:
    """
    Builds and runs the full BSFC processing pipeline.

    Pipeline order per spec H-1:
      1. INTAKE — scan + classify
      2. LOAD — route to loader, extract metadata
      3. NORMALIZE — standardise metadata keys/values
      4. DEDUPLICATE — check for duplicates, quarantine matches
      5. JUNK FILTER — classify unwanted files, quarantine junk
      6. ORGANIZE — assign semantic destination path, create symlink
      7. TIMELINE — create YYYY/MM/DD/HH entry and update index
      8. SEARCH INDEX — update tag index for search
      9. LOG — write summary to log engine
    """

    def __init__(
        self,
        config: BSFCConfig,
        logger: BSFCLogger,
        system_state: SystemState | None = None,
        comfyui_client: Any | None = None,
    ) -> None:
        self._config = config
        self._logger = logger
        self._state = system_state
        self._comfyui = comfyui_client

        # Build subsystems
        self._intake = IntakeBlaster(config, logger)
        self._junk_filter = JunkFilter(config, logger)
        self._dedup = DuplicateResolver(config, logger)
        self._normalizer = MetadataNormalizer(config, logger)
        self._organizer = LibraryOrganizer(config, logger)
        self._timeline = TimelineEngine(config, logger)
        self._search = SearchEngine(config, logger)
        self._loaders: dict[str, BaseLoader] = self._build_loader_map()

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def build_pipeline(self) -> None:
        """Ensure all output directories exist before a run."""
        self._config.ensure_directories()
        self._logger.log_info("Pipeline directories verified")

    def run(self, source_dir: Path | None = None) -> RunResult:
        """
        Process all files in *source_dir* (defaults to config.intake_dir).
        Returns a RunResult summary.
        """
        src = source_dir or self._config.intake_dir
        result = RunResult(start_time=datetime.now())

        self._logger.log_info(f"Orchestrator.run() starting — source={src}")
        entries = self._intake.scan(src)

        for entry in entries:
            fp: Path = entry["path"]
            try:
                self._process_single(fp, result)
            except Exception as exc:
                result.errors += 1
                self._logger.log_error("orchestrator", f"{fp.name}: {exc}")

        result.end_time = datetime.now()
        self._search.reload()  # refresh search after run
        self._logger.log_run(result)
        return result

    def run_single(self, file_path: Path) -> bool:
        """Process a single file. Returns True on success."""
        result = RunResult(start_time=datetime.now())
        try:
            self._process_single(file_path, result)
        except Exception:
            return False
        return result.errors == 0

    # ------------------------------------------------------------------
    # Private — spec pipeline order
    # ------------------------------------------------------------------

    def _process_single(self, fp: Path, result: RunResult) -> None:
        """
        Core per-file pipeline — mutates *result* in place.

        Spec order (H-1):
          1. Intake classify
          2. Load (extract metadata)
          3. Normalize
          4. Deduplicate
          5. Junk filter
          6. Organize (symlink into library)
          7. Timeline
          8. Search index
          9. Log
        """

        # Step 1 — INTAKE: classify
        media_type = self._intake.classify(fp)

        # Step 2 — LOAD: route to correct loader, extract metadata
        loader = self._loaders.get(self._intake.route(media_type))
        if loader is None:
            # No loader for this category (e.g. "other" routes to the junk filter).
            # Run the junk filter so junk-by-name / zero-byte / temp files are
            # quarantined as junk rather than miscounted as errors. Only a
            # genuinely-unsupported, non-junk file counts as an error.
            is_junk, rule = self._junk_filter.is_junk(fp)
            if is_junk:
                self._junk_filter.quarantine(fp, rule)
                result.junk += 1
            else:
                self._logger.log_error(
                    "orchestrator", f"No loader for '{media_type}': {fp.name}"
                )
                result.errors += 1
            return
        metadata = loader.process(fp)

        # Step 3 — NORMALIZE
        metadata = self._normalizer.normalize(metadata, media_type)
        valid, issues = self._normalizer.validate(metadata, media_type)
        if not valid:
            self._logger.log_error(
                "orchestrator",
                f"Metadata invalid for {fp.name}: {issues}"
            )
            result.errors += 1
            return

        # Step 4 — DEDUPLICATE
        dup_group = self._dedup.check(fp)
        if dup_group:
            self._dedup.quarantine(fp, dup_group.reason)
            result.duplicates += 1
            return

        # Step 5 — JUNK FILTER
        is_junk, rule = self._junk_filter.is_junk(fp)
        if is_junk:
            self._junk_filter.quarantine(fp, rule)
            result.junk += 1
            return

        # Step 6 — ORGANIZE (symlink into library)
        try:
            self._organizer.place(fp, metadata, media_type)
        except BSFCError as exc:
            self._logger.log_error("orchestrator", f"Organise failed: {exc}")

        # Step 7 — TIMELINE
        self._timeline.add_to_index(
            self._timeline.create_timeline_entry(fp, metadata, media_type)
        )

        # Step 8 — SEARCH INDEX (via normalizer CSV)
        self._normalizer.index(metadata)

        # Step 9 — register in dedup for future comparisons
        self._dedup.register(fp, metadata)

        result.processed += 1

    def _build_loader_map(self) -> dict[str, BaseLoader]:
        return {
            "image_loader": ImageLoader(self._config, self._logger, self._comfyui),
            "audio_loader": AudioLoader(self._config, self._logger, self._comfyui),
            "video_loader": VideoLoader(self._config, self._logger, self._comfyui),
            "document_loader": DocumentLoader(self._config, self._logger, self._comfyui),
        }
