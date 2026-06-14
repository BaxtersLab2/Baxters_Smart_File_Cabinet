"""Base Loader Interface — abstract template for all loaders (D-2)."""

from __future__ import annotations

import json
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

from bsfc.config import BSFCConfig, LOADER_VERSION, TIMESTAMP_FORMAT
from bsfc.errors import LoaderError
from bsfc.logger import BSFCLogger


class BaseLoader(ABC):
    """
    Abstract base class for all BSFC file loaders.
    Template method pattern: process() calls the abstract hooks in order.
    """

    loader_type: str = "base"

    def __init__(
        self,
        config: BSFCConfig,
        logger: BSFCLogger,
        comfyui_client: Any | None = None,
    ) -> None:
        self._config = config
        self._logger = logger
        self._comfyui = comfyui_client

    # ------------------------------------------------------------------
    # Template method — do NOT override
    # ------------------------------------------------------------------

    def process(self, source_path: Path) -> dict:
        """
        Full processing pipeline for one file.
        Returns metadata dict on success and raises LoaderError on failure.
        """
        if not source_path.exists():
            raise LoaderError(str(source_path), self.loader_type, "File not found")

        metadata = self.extract_metadata(source_path)
        self.validate_metadata(metadata, source_path)

        if self._comfyui is not None:
            metadata = self.enhance_with_comfyui(metadata, source_path)

        out_path = self.write_output(metadata, source_path)
        metadata["loader_output_path"] = str(out_path) if out_path else None

        self._logger.log_action(
            self.loader_type, "processed", str(source_path),
            f"tags={metadata.get('tags', [])}"
        )
        return metadata

    # ------------------------------------------------------------------
    # Abstract hooks — subclasses MUST implement extract_metadata
    # ------------------------------------------------------------------

    @abstractmethod
    def extract_metadata(self, source_path: Path) -> dict:
        """
        Extract all available metadata from source_path.
        Must return a dict with at least: title, media_type, tags, file_path.
        """

    # ------------------------------------------------------------------
    # Default hooks — subclasses MAY override
    # ------------------------------------------------------------------

    def validate_metadata(self, metadata: dict, source_path: Path) -> None:
        """Raise LoaderError if required fields are missing."""
        required = ("title", "media_type", "tags", "file_path")
        missing = [k for k in required if k not in metadata]
        if missing:
            raise LoaderError(
                str(source_path), self.loader_type,
                f"Metadata missing required fields: {missing}"
            )

    def write_output(self, metadata: dict, source_path: Path) -> Path | None:
        """
        Write sidecar JSON to the loader output directory.
        Returns the written path, or None if skipped.
        """
        try:
            out_dir = self._config.project_root / "output" / self.loader_type
            out_dir.mkdir(parents=True, exist_ok=True)
            out_path = out_dir / (source_path.stem + ".meta.json")
            payload = {
                **metadata,
                "loader_type": self.loader_type,
                "loader_version": LOADER_VERSION,
            }
            # Ensure Path objects are serialised as strings
            payload = _serialise(payload)
            out_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
            return out_path
        except OSError as exc:
            raise LoaderError(str(source_path), self.loader_type, str(exc)) from exc

    def enhance_with_comfyui(self, metadata: dict, source_path: Path) -> dict:
        """
        Optional ComfyUI enhancement.  Default is a no-op that returns metadata
        unchanged.  Override in loaders that support AI enhancement.
        """
        return metadata


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _serialise(obj: Any) -> Any:
    """Recursively convert Path and non-JSON-serialisable types to str."""
    if isinstance(obj, Path):
        return str(obj)
    if isinstance(obj, dict):
        return {k: _serialise(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_serialise(v) for v in obj]
    return obj
