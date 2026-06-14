"""Audio Loader — ffprobe-based metadata extraction (D-4)."""

from __future__ import annotations

import datetime
import json
import subprocess
from pathlib import Path

from bsfc.config import BSFCConfig, TIMESTAMP_FORMAT
from bsfc.errors import LoaderError
from bsfc.logger import BSFCLogger
from bsfc.loaders.base_loader import BaseLoader


class AudioLoader(BaseLoader):
    """Extracts audio metadata via ffprobe."""

    loader_type = "audio_loader"

    def extract_metadata(self, source_path: Path) -> dict:
        probe = _ffprobe(source_path, self.loader_type)

        fmt_info = probe.get("format", {})
        streams = probe.get("streams", [])
        audio_stream = next((s for s in streams if s.get("codec_type") == "audio"), {})
        tags_raw: dict = {**fmt_info.get("tags", {}), **audio_stream.get("tags", {})}

        # Normalise tag keys to lowercase
        tags_raw = {k.lower(): v for k, v in tags_raw.items()}

        title = tags_raw.get("title") or source_path.stem
        artist = tags_raw.get("artist") or tags_raw.get("album_artist") or ""
        album = tags_raw.get("album") or ""
        genre = tags_raw.get("genre") or ""
        date = tags_raw.get("date") or tags_raw.get("year") or ""

        duration_s = float(fmt_info.get("duration", 0) or 0)
        bit_rate = int(fmt_info.get("bit_rate", 0) or 0)
        codec = audio_stream.get("codec_name", "")
        channels = int(audio_stream.get("channels", 0) or 0)
        sample_rate = int(audio_stream.get("sample_rate", 0) or 0)

        derived_tags: list[str] = [codec or source_path.suffix.lstrip(".")]
        if genre:
            derived_tags.append(genre.strip().lower())
        if channels == 1:
            derived_tags.append("mono")
        elif channels == 2:
            derived_tags.append("stereo")
        elif channels > 2:
            derived_tags.append("surround")

        stat = source_path.stat()
        return {
            "title": title,
            "file_path": str(source_path),
            "media_type": "audio",
            "artist": artist,
            "album": album,
            "genre": genre,
            "date": date,
            "duration_seconds": round(duration_s, 2),
            "bit_rate": bit_rate,
            "codec": codec,
            "channels": channels,
            "sample_rate": sample_rate,
            "tags": derived_tags,
            "raw_tags": tags_raw,
            "file_size": stat.st_size,
            "date_indexed": datetime.datetime.now().strftime(TIMESTAMP_FORMAT),
        }

    def enhance_with_comfyui(self, metadata: dict, source_path: Path) -> dict:
        """Request AI-generated tags from ComfyUI if available."""
        if self._comfyui is None:
            return metadata
        try:
            ai_tags = self._comfyui.get_audio_tags(source_path)
            if ai_tags:
                merged = list(dict.fromkeys(metadata.get("tags", []) + ai_tags))
                metadata["tags"] = merged
                metadata["comfyui_enhanced"] = True
        except Exception as exc:
            self._logger.log_error("audio_loader", f"ComfyUI enhancement failed: {exc}")
        return metadata


# ---------------------------------------------------------------------------
# Shared ffprobe helper
# ---------------------------------------------------------------------------

def _ffprobe(source_path: Path, loader_type: str) -> dict:
    """Run ffprobe and return parsed JSON. Raises LoaderError on failure."""
    cmd = [
        "ffprobe", "-v", "quiet",
        "-print_format", "json",
        "-show_format", "-show_streams",
        str(source_path),
    ]
    try:
        result = subprocess.run(
            cmd, capture_output=True, text=True, timeout=60, check=False
        )
    except FileNotFoundError as exc:
        raise LoaderError(str(source_path), loader_type, "ffprobe not found in PATH") from exc
    except subprocess.TimeoutExpired as exc:
        raise LoaderError(str(source_path), loader_type, "ffprobe timed out") from exc

    if result.returncode != 0:
        raise LoaderError(
            str(source_path), loader_type,
            f"ffprobe error (rc={result.returncode}): {result.stderr[:200]}"
        )
    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise LoaderError(str(source_path), loader_type, f"Invalid ffprobe JSON: {exc}") from exc
