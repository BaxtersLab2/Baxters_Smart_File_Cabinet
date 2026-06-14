"""Video Loader — ffprobe + optional ffmpeg keyframe extraction (D-5)."""

from __future__ import annotations

import datetime
import subprocess
from pathlib import Path

from bsfc.config import BSFCConfig, TIMESTAMP_FORMAT
from bsfc.errors import LoaderError
from bsfc.logger import BSFCLogger
from bsfc.loaders.base_loader import BaseLoader
from bsfc.loaders.audio_loader import _ffprobe


class VideoLoader(BaseLoader):
    """Extracts video metadata via ffprobe; optionally pulls keyframe thumbnails."""

    loader_type = "video_loader"

    def extract_metadata(self, source_path: Path) -> dict:
        probe = _ffprobe(source_path, self.loader_type)

        fmt_info = probe.get("format", {})
        streams = probe.get("streams", [])
        video_stream = next((s for s in streams if s.get("codec_type") == "video"), {})
        audio_stream = next((s for s in streams if s.get("codec_type") == "audio"), {})
        tags_raw: dict = {**fmt_info.get("tags", {}), **video_stream.get("tags", {})}
        tags_raw = {k.lower(): v for k, v in tags_raw.items()}

        title = tags_raw.get("title") or source_path.stem
        width = int(video_stream.get("width", 0) or 0)
        height = int(video_stream.get("height", 0) or 0)
        duration_s = float(fmt_info.get("duration", 0) or 0)
        bit_rate = int(fmt_info.get("bit_rate", 0) or 0)
        video_codec = video_stream.get("codec_name", "")
        audio_codec = audio_stream.get("codec_name", "")

        # Frame rate as fraction string e.g. "30000/1001"
        r_frame_rate = video_stream.get("r_frame_rate", "")
        fps = _parse_fps(r_frame_rate)

        tags: list[str] = [video_codec or source_path.suffix.lstrip(".")]
        if width >= 3840:
            tags.append("4k")
        elif width >= 1920:
            tags.append("1080p")
        elif width >= 1280:
            tags.append("720p")
        if audio_codec:
            tags.append(audio_codec)

        stat = source_path.stat()
        metadata = {
            "title": title,
            "file_path": str(source_path),
            "media_type": "video",
            "width": width,
            "height": height,
            "duration_seconds": round(duration_s, 2),
            "fps": fps,
            "video_codec": video_codec,
            "audio_codec": audio_codec,
            "bit_rate": bit_rate,
            "tags": tags,
            "raw_tags": tags_raw,
            "file_size": stat.st_size,
            "date_indexed": datetime.datetime.now().strftime(TIMESTAMP_FORMAT),
            "keyframes": [],
        }

        # Extract keyframe thumbnails (best effort — ignore if ffmpeg missing)
        keyframes = _extract_keyframes(source_path, self._config, duration_s)
        metadata["keyframes"] = [str(k) for k in keyframes]

        return metadata


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _parse_fps(r_frame_rate: str) -> float:
    """Parse '30000/1001' → 29.97, or '30/1' → 30.0. Returns 0.0 on error."""
    try:
        if "/" in r_frame_rate:
            num, den = r_frame_rate.split("/")
            if int(den) == 0:
                return 0.0
            return round(int(num) / int(den), 3)
        return float(r_frame_rate)
    except (ValueError, ZeroDivisionError):
        return 0.0


def _extract_keyframes(
    source_path: Path, config: BSFCConfig, duration_s: float
) -> list[Path]:
    """
    Use ffmpeg to extract up to 5 evenly spaced keyframes.
    Stores thumbs in <output>/video_loader/thumbs/<stem>/.
    Returns list of written paths; returns [] silently on any error.
    """
    if duration_s <= 0:
        return []

    thumb_dir = config.project_root / "output" / "video_loader" / "thumbs" / source_path.stem
    thumb_dir.mkdir(parents=True, exist_ok=True)
    paths: list[Path] = []

    intervals = [duration_s * i / 6 for i in range(1, 6)]
    for idx, ts in enumerate(intervals):
        out_path = thumb_dir / f"frame_{idx:02d}.jpg"
        cmd = [
            "ffmpeg", "-y",
            "-ss", str(round(ts, 2)),
            "-i", str(source_path),
            "-frames:v", "1",
            "-q:v", "5",
            str(out_path),
        ]
        try:
            subprocess.run(
                cmd, capture_output=True, timeout=30, check=False
            )
            if out_path.exists():
                paths.append(out_path)
        except (FileNotFoundError, subprocess.TimeoutExpired):
            break  # ffmpeg not available; skip all

    return paths
