"""Vision Tagger — auto-tag images using the local vision server on port 8082."""

from __future__ import annotations

import base64
import json
import os
from pathlib import Path
from typing import Any

# Vision server endpoint (matches gguf chatbox port 8082)
VISION_SERVER_URL = "http://127.0.0.1:8082/v1/chat/completions"
_TIMEOUT = 60  # seconds

# System prompt for metadata extraction
_SYSTEM_PROMPT = (
    "You are a file metadata assistant. When given an image, respond ONLY with a "
    "valid JSON object — no markdown, no commentary — containing these fields:\n"
    "{\n"
    '  "subjects": ["primary subject", ...],\n'
    '  "scene_type": "indoor|outdoor|abstract|document|screenshot|diagram|other",\n'
    '  "dominant_colors": ["color1", "color2"],\n'
    '  "tags": ["tag1", "tag2", "tag3", ...],\n'
    '  "description": "one sentence description",\n'
    '  "suggested_filename": "slug_style_name_no_ext"\n'
    "}\n"
    "Keep tags concise (max 10), lowercase, no spaces. "
    "subjects should name the main objects/people visible."
)


class VisionTagger:
    """
    Sends an image to the local llama.cpp vision server (port 8082) and
    returns structured metadata tags.

    Usage::

        tagger = VisionTagger()
        if tagger.is_available():
            meta = tagger.tag_image(Path("photo.jpg"))
            # meta = {"subjects": [...], "tags": [...], ...}
    """

    def __init__(self, server_url: str = VISION_SERVER_URL, timeout: int = _TIMEOUT) -> None:
        self._url     = server_url
        self._timeout = timeout

    def is_available(self) -> bool:
        """Quick TCP check — returns True if vision server is listening."""
        import socket
        try:
            host, port = "127.0.0.1", 8082
            with socket.create_connection((host, port), timeout=2):
                return True
        except OSError:
            return False

    def tag_image(self, image_path: Path) -> dict[str, Any]:
        """
        Send *image_path* to the vision server and return parsed metadata.

        Returns a dict with at minimum:
            subjects, scene_type, dominant_colors, tags,
            description, suggested_filename

        On failure raises ``VisionTagError`` with a human-readable message.
        """
        image_path = Path(image_path)
        if not image_path.is_file():
            raise VisionTagError(f"File not found: {image_path}")

        b64 = _encode_image(image_path)
        mime = _mime_type(image_path)

        payload = {
            "model": "vision",
            "max_tokens": 512,
            "temperature": 0.1,
            "messages": [
                {"role": "system", "content": _SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "image_url",
                            "image_url": {"url": f"data:{mime};base64,{b64}"},
                        },
                        {"type": "text", "text": "Extract metadata from this image."},
                    ],
                },
            ],
        }

        try:
            import requests  # already in requirements.txt
        except ImportError as exc:
            raise VisionTagError("requests library not installed") from exc

        try:
            resp = requests.post(
                self._url,
                json=payload,
                timeout=self._timeout,
                headers={"Content-Type": "application/json"},
            )
            resp.raise_for_status()
        except requests.exceptions.ConnectionError:
            raise VisionTagError(
                "Vision server not reachable at port 8082. Start it in GGUF Chatbox → SERVER → Vision Server."
            )
        except requests.exceptions.Timeout:
            raise VisionTagError("Vision server timed out — image may be too large or server is busy.")
        except requests.exceptions.RequestException as exc:
            raise VisionTagError(f"HTTP error: {exc}")

        return _parse_response(resp.json())

    def tag_batch(
        self,
        image_paths: list[Path],
        on_progress=None,
    ) -> list[tuple[Path, dict | Exception]]:
        """
        Tag multiple images.  Calls ``on_progress(i, total, path)`` if provided.
        Returns list of (path, result_or_exception).
        """
        results = []
        total = len(image_paths)
        for i, path in enumerate(image_paths):
            if on_progress:
                on_progress(i, total, path)
            try:
                meta = self.tag_image(path)
                results.append((path, meta))
            except VisionTagError as exc:
                results.append((path, exc))
        return results


class VisionTagError(Exception):
    """Raised when the vision tagging request fails."""


# ── Helpers ────────────────────────────────────────────────────────────────

def _encode_image(path: Path) -> str:
    data = path.read_bytes()
    return base64.b64encode(data).decode("ascii")


def _mime_type(path: Path) -> str:
    ext = path.suffix.lower()
    return {
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".png": "image/png",
        ".gif": "image/gif",
        ".bmp": "image/bmp",
        ".webp": "image/webp",
    }.get(ext, "image/jpeg")


def _parse_response(response: dict) -> dict[str, Any]:
    """Extract and parse the JSON content from an OpenAI-format response."""
    try:
        content = response["choices"][0]["message"]["content"]
    except (KeyError, IndexError) as exc:
        raise VisionTagError(f"Unexpected response structure: {exc}") from exc

    # Strip markdown fences if present
    content = content.strip()
    if content.startswith("```"):
        lines = content.splitlines()
        content = "\n".join(
            l for l in lines if not l.strip().startswith("```")
        ).strip()

    try:
        parsed = json.loads(content)
    except json.JSONDecodeError as exc:
        raise VisionTagError(f"Vision server returned non-JSON: {exc}\nRaw: {content[:200]}") from exc

    # Ensure minimum keys with safe defaults
    defaults: dict[str, Any] = {
        "subjects": [],
        "scene_type": "other",
        "dominant_colors": [],
        "tags": [],
        "description": "",
        "suggested_filename": "",
    }
    defaults.update(parsed)
    return defaults
