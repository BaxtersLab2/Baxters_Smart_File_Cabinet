"""ComfyUI Enhancement Hooks — loader integration points for AI tagging (G-2)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from bsfc.comfyui_client import ComfyUIClient
from bsfc.config import BSFCConfig
from bsfc.logger import BSFCLogger


class EnhancementHooks:
    """
    Thin façade connecting loaders to the ComfyUI client.

    Loaders call enhance(metadata, source_path) and receive back
    an updated metadata dict.  If ComfyUI is unavailable the original
    metadata is returned unchanged — no exception is raised.
    """

    def __init__(
        self,
        config: BSFCConfig,
        logger: BSFCLogger,
        client: ComfyUIClient | None = None,
    ) -> None:
        self._config = config
        self._logger = logger
        self._client = client

    @property
    def available(self) -> bool:
        """True if a ComfyUI client is configured and contactable."""
        if self._client is None:
            return False
        return self._client.ping()

    def enhance(self, metadata: dict[str, Any], source_path: Path) -> dict[str, Any]:
        """
        Route to the appropriate AI tagger based on media_type.
        Always returns metadata (possibly unchanged).
        """
        if self._client is None:
            return metadata

        media = metadata.get("media_type", "")
        try:
            if media == "image":
                ai_tags = self._client.get_image_tags(source_path)
            elif media == "audio":
                ai_tags = self._client.get_audio_tags(source_path)
            else:
                return metadata  # No AI hook for other types in v1.0

            if ai_tags:
                existing = metadata.get("tags", [])
                merged = list(dict.fromkeys(existing + ai_tags))
                metadata["tags"] = merged
                metadata["comfyui_enhanced"] = True
                self._logger.log_action(
                    "comfyui_hooks", "enhanced", str(source_path),
                    f"added={ai_tags[:5]}"
                )
        except Exception as exc:
            self._logger.log_error("comfyui_hooks", f"Enhancement error: {exc}")

        return metadata

    def is_ready(self) -> bool:
        """Check whether ComfyUI is ready (alias for available)."""
        return self.available
