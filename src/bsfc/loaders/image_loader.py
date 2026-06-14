"""Image Loader — Pillow-based metadata extraction (D-3)."""

from __future__ import annotations

import datetime
from pathlib import Path

from bsfc.config import BSFCConfig, TIMESTAMP_FORMAT
from bsfc.errors import LoaderError
from bsfc.logger import BSFCLogger
from bsfc.loaders.base_loader import BaseLoader

try:
    from PIL import Image, ExifTags, UnidentifiedImageError
    _PILLOW_AVAILABLE = True
except ImportError:
    _PILLOW_AVAILABLE = False


class ImageLoader(BaseLoader):
    """Extracts EXIF and basic image metadata using Pillow."""

    loader_type = "image_loader"

    def extract_metadata(self, source_path: Path) -> dict:
        if not _PILLOW_AVAILABLE:
            raise LoaderError(str(source_path), self.loader_type, "Pillow is not installed")

        try:
            with Image.open(source_path) as img:
                width, height = img.size
                mode = img.mode
                fmt = img.format or source_path.suffix.lstrip(".").upper()
                exif_raw = img._getexif() if hasattr(img, "_getexif") else None
        except UnidentifiedImageError as exc:
            raise LoaderError(str(source_path), self.loader_type, f"Cannot open image: {exc}") from exc
        except OSError as exc:
            raise LoaderError(str(source_path), self.loader_type, str(exc)) from exc

        exif: dict = {}
        if exif_raw:
            for tag_id, value in exif_raw.items():
                tag = ExifTags.TAGS.get(tag_id, str(tag_id))
                try:
                    exif[tag] = str(value)
                except Exception:
                    pass

        date_taken = exif.get("DateTimeOriginal") or exif.get("DateTime") or ""
        tags: list[str] = [fmt.lower(), mode.lower()]
        if width >= 3840:
            tags.append("4k")
        elif width >= 1920:
            tags.append("hd")
        camera = exif.get("Make", "")
        if camera:
            tags.append(camera.strip().lower().replace(" ", "_"))

        stat = source_path.stat()
        return {
            "title": source_path.stem,
            "file_path": str(source_path),
            "media_type": "image",
            "format": fmt,
            "width": width,
            "height": height,
            "color_mode": mode,
            "date_taken": date_taken,
            "exif": exif,
            "tags": tags,
            "file_size": stat.st_size,
            "date_indexed": datetime.datetime.now().strftime(TIMESTAMP_FORMAT),
        }

    def enhance_with_comfyui(self, metadata: dict, source_path: Path) -> dict:
        """Request AI-generated tags from ComfyUI if available."""
        if self._comfyui is None:
            return metadata
        try:
            ai_tags = self._comfyui.get_image_tags(source_path)
            if ai_tags:
                merged = list(dict.fromkeys(metadata.get("tags", []) + ai_tags))
                metadata["tags"] = merged
                metadata["comfyui_enhanced"] = True
        except Exception as exc:
            self._logger.log_error("image_loader", f"ComfyUI enhancement failed: {exc}")
        return metadata
