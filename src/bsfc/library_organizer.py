"""Library Organizer — compute destination paths and create symlinks (E-4)."""

from __future__ import annotations

import os
import re
import shutil
from pathlib import Path
from typing import Any

from bsfc.config import BSFCConfig
from bsfc.errors import BSFCError
from bsfc.logger import BSFCLogger


class LibraryOrganizer:
    """
    Computes the canonical library path for a file and creates a symlink there.
    Files stay in place; the library is a navigable view via symlinks.
    Per spec E-4.
    """

    def __init__(self, config: BSFCConfig, logger: BSFCLogger) -> None:
        self._config = config
        self._logger = logger

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def compute_library_path(
        self, file_path: Path, metadata: dict[str, Any], file_type: str
    ) -> Path:
        """
        Determine semantic destination path per spec E-4.
        Returns full destination path including filename.
        Does NOT move or link the file.
        """
        lib = self._config.library_dir

        if file_type == "audio":
            instrument = sanitize_dirname(metadata.get("instrument") or "unknown_instrument")
            genre = sanitize_dirname(metadata.get("genre") or "unknown_genre")
            bpm = sanitize_dirname(str(metadata.get("bpm") or "unknown_bpm"))
            dest_dir = lib / "audio" / instrument / genre / bpm

        elif file_type == "image":
            subjects = metadata.get("subjects", [])
            primary_subject = sanitize_dirname(
                subjects[0] if subjects else "unknown_subject"
            )
            tags = metadata.get("tags", [])
            primary_tag = sanitize_dirname(
                tags[0] if tags else "untagged"
            )
            dest_dir = lib / "images" / primary_subject / primary_tag

        elif file_type == "video":
            tags = metadata.get("tags", [])
            primary_tag = sanitize_dirname(
                tags[0] if tags else "untagged"
            )
            dest_dir = lib / "video" / primary_tag

        elif file_type == "document":
            topic = sanitize_dirname(metadata.get("topic") or "general")
            dest_dir = lib / "documents" / topic

        elif file_type == "code":
            language = sanitize_dirname(metadata.get("language") or "unknown_language")
            module_type = sanitize_dirname(metadata.get("module_type") or "misc")
            dest_dir = lib / "code" / language / module_type

        else:
            dest_dir = lib / "_unassigned"

        return dest_dir / file_path.name

    def place(
        self, file_path: Path, metadata: dict[str, Any], file_type: str
    ) -> Path:
        """
        Create a library entry at the destination pointing at the original file.
        Per spec E-4:
        - Files stay in place; library is a navigable view
        - If name conflict: append _v2, _v3, etc. to link name

        Prefers a symlink. On platforms/users where symlinks aren't permitted
        (e.g. Windows without the symlink privilege) it falls back to a hardlink,
        then to a full copy, so the library view is still built. Raises BSFCError
        only when none of those methods succeed.
        """
        dest = self.compute_library_path(file_path, metadata, file_type)
        dest = _resolve_collision(dest)

        dest.parent.mkdir(parents=True, exist_ok=True)
        method = _link_or_copy(file_path.resolve(), dest)
        if method is None:
            raise BSFCError(
                f"Cannot place {file_path} into library at {dest} "
                f"(symlink, hardlink and copy all failed)"
            )

        self._logger.log_action(
            "library_organizer", "place", str(file_path),
            f"link={dest} method={method}"
        )
        return dest

    def place_batch(self, records: list[dict]) -> dict:
        """
        Each record: {"file_path": Path, "metadata": dict, "file_type": str}
        Returns per spec E-4:
        {
            "total": int,
            "placed": int,
            "unassigned": int,
            "details": [{"file": str, "library_path": str}]
        }
        """
        total = len(records)
        placed = 0
        unassigned = 0
        details: list[dict] = []

        for rec in records:
            fp = rec["file_path"]
            md = rec["metadata"]
            ft = rec["file_type"]
            try:
                link_path = self.place(fp, md, ft)
                placed += 1
                if ft not in ("audio", "image", "video", "document", "code"):
                    unassigned += 1
                details.append({"file": str(fp), "library_path": str(link_path)})
            except BSFCError as exc:
                self._logger.log_error("library_organizer", str(exc))
                details.append({"file": str(fp), "library_path": ""})

        return {
            "total": total,
            "placed": placed,
            "unassigned": unassigned,
            "details": details,
        }

    def plan(self, file_path: Path, metadata: dict[str, Any], file_type: str) -> dict[str, str]:
        """Return a preview of the placement without actually linking."""
        dest = self.compute_library_path(file_path, metadata, file_type)
        return {
            "source": str(file_path),
            "destination": str(dest),
        }


# ---------------------------------------------------------------------------
# Module-level helpers
# ---------------------------------------------------------------------------

def sanitize_dirname(name: str) -> str:
    """
    Per spec E-4:
    - Lowercase
    - Replace spaces with underscores
    - Remove characters not in [a-z0-9_-]
    - Truncate to 64 characters
    - If empty after cleaning, return "untitled"
    """
    cleaned = name.lower().strip()
    cleaned = cleaned.replace(" ", "_")
    cleaned = re.sub(r"[^a-z0-9_\-]", "", cleaned)
    cleaned = cleaned[:64]
    return cleaned or "untitled"


def _link_or_copy(src: Path, dest: Path) -> str | None:
    """
    Create a library entry for *src* at *dest*, preferring the cheapest method
    that the platform allows. Returns the method used ("symlink" | "hardlink" |
    "copy"), or None if every method failed.

    Order:
      1. symlink  — intended behaviour; a true view (POSIX, or Windows w/ privilege)
      2. hardlink — same data, no extra storage; works on Windows/NTFS same volume
      3. copy     — always works, but duplicates the bytes (cross-volume fallback)
    """
    try:
        os.symlink(str(src), str(dest))
        return "symlink"
    except OSError:
        pass
    try:
        os.link(str(src), str(dest))
        return "hardlink"
    except OSError:
        pass
    try:
        shutil.copy2(str(src), str(dest))
        return "copy"
    except OSError:
        return None


def _resolve_collision(dest: Path) -> Path:
    """If *dest* exists, append _v2, _v3, … to stem until a free name is found."""
    if not dest.exists():
        return dest
    stem, ext = dest.stem, dest.suffix
    for n in range(2, 10000):
        candidate = dest.parent / f"{stem}_v{n}{ext}"
        if not candidate.exists():
            return candidate
    import time
    return dest.parent / f"{stem}_{int(time.time())}{ext}"
