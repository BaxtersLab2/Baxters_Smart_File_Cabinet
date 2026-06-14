"""ComfyUI REST Client — optional AI enhancement integration (G-1)."""

from __future__ import annotations

import json
import time
import uuid
from pathlib import Path
from typing import Any

from bsfc.config import BSFCConfig, COMFYUI_TIMEOUT_SECONDS
from bsfc.errors import ComfyUIError
from bsfc.logger import BSFCLogger

try:
    import requests as _requests
    _REQUESTS_AVAILABLE = True
except ImportError:
    _REQUESTS_AVAILABLE = False

_POLL_INTERVAL = 0.5  # seconds between status poll attempts


class ComfyUIClient:
    """
    Thin REST client for a locally running ComfyUI instance.
    All methods degrade gracefully when ComfyUI is unavailable.
    """

    def __init__(self, config: BSFCConfig, logger: BSFCLogger) -> None:
        self._config = config
        self._logger = logger
        self._base_url = (
            f"http://{config.comfyui_host}:{config.comfyui_port}"
        )
        self._client_id = str(uuid.uuid4())
        self._available: bool | None = None  # None = not yet checked

    # ------------------------------------------------------------------
    # Connection check
    # ------------------------------------------------------------------

    def ping(self) -> bool:
        """
        Return True if ComfyUI is reachable at the configured address.
        Caches result in self._available so subsequent calls are fast.
        """
        if not _REQUESTS_AVAILABLE:
            self._available = False
            return False
        try:
            resp = _requests.get(
                f"{self._base_url}/system_stats",
                timeout=5
            )
            self._available = resp.status_code == 200
        except Exception:
            self._available = False
        return bool(self._available)

    # ------------------------------------------------------------------
    # Prompt submission
    # ------------------------------------------------------------------

    def submit_prompt(self, workflow: dict[str, Any]) -> str:
        """
        Submit a ComfyUI workflow and return the prompt_id.
        Raises ComfyUIError on failure.
        """
        self._require_available()
        payload = {"prompt": workflow, "client_id": self._client_id}
        try:
            resp = _requests.post(
                f"{self._base_url}/prompt",
                json=payload,
                timeout=COMFYUI_TIMEOUT_SECONDS
            )
            resp.raise_for_status()
            data = resp.json()
            prompt_id = data.get("prompt_id")
            if not prompt_id:
                raise ComfyUIError(self._base_url, "No prompt_id in response")
            return str(prompt_id)
        except ComfyUIError:
            raise
        except Exception as exc:
            raise ComfyUIError(self._base_url, f"submit_prompt failed: {exc}") from exc

    def get_result(self, prompt_id: str) -> dict[str, Any]:
        """
        Poll ComfyUI until *prompt_id* finishes. Returns the outputs dict.
        Raises ComfyUIError on timeout or HTTP error.
        """
        self._require_available()
        deadline = time.monotonic() + COMFYUI_TIMEOUT_SECONDS
        while time.monotonic() < deadline:
            try:
                resp = _requests.get(
                    f"{self._base_url}/history/{prompt_id}",
                    timeout=10
                )
                resp.raise_for_status()
                history = resp.json()
                if prompt_id in history:
                    return history[prompt_id].get("outputs", {})
            except ComfyUIError:
                raise
            except Exception as exc:
                raise ComfyUIError(self._base_url, f"get_result failed: {exc}") from exc
            time.sleep(_POLL_INTERVAL)

        raise ComfyUIError(self._base_url, f"Timeout waiting for prompt {prompt_id}")

    # ------------------------------------------------------------------
    # High-level tag helpers used by loaders
    # ------------------------------------------------------------------

    def get_image_tags(self, image_path: Path) -> list[str]:
        """
        Send an image to ComfyUI for AI tagging and return tag strings.
        Returns [] if ComfyUI is unavailable or the request fails.
        """
        if not self._is_available():
            return []
        try:
            workflow = _make_image_tag_workflow(image_path)
            pid = self.submit_prompt(workflow)
            outputs = self.get_result(pid)
            return _parse_tags_from_outputs(outputs)
        except ComfyUIError as exc:
            self._logger.log_error("comfyui_client", str(exc))
            return []

    def get_audio_tags(self, audio_path: Path) -> list[str]:
        """
        Request AI-generated genre/mood tags for an audio file.
        Returns [] if ComfyUI is unavailable or the request fails.
        BSFC v1.0 ships a placeholder workflow; extend in v1.1.
        """
        if not self._is_available():
            return []
        try:
            workflow = _make_audio_tag_workflow(audio_path)
            pid = self.submit_prompt(workflow)
            outputs = self.get_result(pid)
            return _parse_tags_from_outputs(outputs)
        except ComfyUIError as exc:
            self._logger.log_error("comfyui_client", str(exc))
            return []

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _is_available(self) -> bool:
        if self._available is None:
            return self.ping()
        return bool(self._available)

    def _require_available(self) -> None:
        if not _REQUESTS_AVAILABLE:
            raise ComfyUIError(self._base_url, "requests library not installed")
        if not self._is_available():
            raise ComfyUIError(
                self._base_url,
                f"ComfyUI not reachable at {self._base_url}"
            )


# ---------------------------------------------------------------------------
# Workflow builders (minimal placeholders — extend per installation)
# ---------------------------------------------------------------------------

def _make_image_tag_workflow(image_path: Path) -> dict:
    """Return a minimal ComfyUI API-format workflow for image captioning."""
    return {
        "1": {
            "class_type": "LoadImage",
            "inputs": {"image": str(image_path), "upload": "image"},
        },
        "2": {
            "class_type": "WD14Tagger|pysssss",
            "inputs": {
                "model": "wd-v1-4-moat-tagger-v2",
                "threshold": 0.35,
                "image": ["1", 0],
            },
        },
    }


def _make_audio_tag_workflow(audio_path: Path) -> dict:
    """Placeholder — audio tagging would require a custom ComfyUI node."""
    return {
        "1": {
            "class_type": "AudioTagNode",
            "inputs": {"audio_path": str(audio_path)},
        }
    }


def _parse_tags_from_outputs(outputs: dict) -> list[str]:
    """
    Extract a flat list of tags from ComfyUI outputs.
    Each node output may be a comma-separated string or a list.
    """
    tags: list[str] = []
    for node_outputs in outputs.values():
        for key, value in (node_outputs if isinstance(node_outputs, dict) else {}).items():
            if isinstance(value, list):
                for item in value:
                    if isinstance(item, str):
                        tags.extend(t.strip() for t in item.split(",") if t.strip())
            elif isinstance(value, str):
                tags.extend(t.strip() for t in value.split(",") if t.strip())
    return list(dict.fromkeys(tags))  # deduplicate, preserve order
