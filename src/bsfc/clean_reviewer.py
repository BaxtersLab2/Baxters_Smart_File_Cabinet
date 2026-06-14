"""Clean Reviewer — scan a folder and propose files for recycle bin.

Workflow:
    1. Scan folder (top-level, non-recursive by default).
    2. Classify every file into one or more deletion-candidate categories.
    3. Return a CleanProposal the GUI can display as a grouped checklist.
    4. send_to_trash(paths) moves approved files to the OS recycle bin.

Categories (shown to user):
    junk            — temp / cache / broken download / zero-byte
    system_noise    — Thumbs.db, .DS_Store, Icon\r, desktop.ini etc.
    duplicate_copy  — obvious copy-suffix names: "file (1).jpg", "file - Copy.jpg"
    empty_file      — 0 bytes, non-hidden
    thumbnail       — tiny file whose name contains thumb/preview keywords
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

# ---------------------------------------------------------------------------
# Deletion categories (user-visible labels)
# ---------------------------------------------------------------------------

CATEGORY_LABELS: dict[str, str] = {
    "junk":           "Junk & Temp Files",
    "system_noise":   "System Noise",
    "duplicate_copy": "Obvious Duplicate Copies",
    "empty_file":     "Empty Files (0 bytes)",
    "thumbnail":      "Tiny Thumbnails / Previews",
}

# ---------------------------------------------------------------------------
# Junk & system noise patterns
# ---------------------------------------------------------------------------

_JUNK_EXTENSIONS: frozenset[str] = frozenset({
    ".tmp", ".temp", ".cache", ".partial", ".download",
    ".crdownload", ".part", ".bak", ".swp",
})

_SYSTEM_NOISE_NAMES: frozenset[str] = frozenset({
    "thumbs.db", ".ds_store", "desktop.ini", "icon\r",
    ".spotlight-v100", ".trashes", ".fseventsd",
    "hiberfil.sys", "pagefile.sys", "swapfile.sys",
})

_TEMP_PREFIXES: tuple[str, ...] = ("._", "~$")
_TEMP_SUFFIXES: tuple[str, ...] = ("~",)

_THUMBNAIL_KEYWORDS: tuple[str, ...] = (
    "thumb", "thumbnail", "preview", "small", "tiny", "_xs", "_sm",
)
_THUMBNAIL_MAX_BYTES: int = 100 * 1024   # 100 KB

# ---------------------------------------------------------------------------
# Duplicate-copy name patterns
# ---------------------------------------------------------------------------

# Matches: "name (1).ext", "name (2).ext" …
_RE_NUMBERED_COPY = re.compile(r"^(.+?) \((\d+)\)$")
# Matches: "name - Copy", "name - Copy (2)"
_RE_DASH_COPY = re.compile(r"^(.+?) - Copy(?: \(\d+\))?$", re.IGNORECASE)
# Matches: "Copy of name", "Copy (2) of name"
_RE_COPY_OF = re.compile(r"^Copy(?: \(\d+\))? of (.+)$", re.IGNORECASE)
# Matches: "name_copy", "name_backup", "name_old", "name_bak"
_RE_SUFFIX_COPY = re.compile(r"^(.+?)[-_](copy|backup|old|bak|orig|duplicate)$", re.IGNORECASE)


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------

@dataclass
class CleanCandidate:
    path: Path
    category: str       # key from CATEGORY_LABELS
    reason: str         # short human reason, e.g. "temp extension .tmp"
    size_bytes: int = 0

    @property
    def label(self) -> str:
        return CATEGORY_LABELS.get(self.category, self.category)

    @property
    def size_str(self) -> str:
        b = self.size_bytes
        if b < 1024:
            return f"{b} B"
        if b < 1024 ** 2:
            return f"{b / 1024:.1f} KB"
        return f"{b / 1024 ** 2:.1f} MB"


@dataclass
class CleanProposal:
    folder: Path
    groups: dict[str, list[CleanCandidate]] = field(default_factory=dict)
    # category → list of candidates

    @property
    def total(self) -> int:
        return sum(len(v) for v in self.groups.values())

    @property
    def total_bytes(self) -> int:
        return sum(c.size_bytes for v in self.groups.values() for c in v)

    def has_candidates(self) -> bool:
        return self.total > 0

    def all_candidates(self) -> list[CleanCandidate]:
        out: list[CleanCandidate] = []
        for lst in self.groups.values():
            out.extend(lst)
        return out

    def size_str(self) -> str:
        b = self.total_bytes
        if b < 1024:
            return f"{b} B"
        if b < 1024 ** 2:
            return f"{b / 1024:.1f} KB"
        return f"{b / 1024 ** 2:.1f} MB"


# ---------------------------------------------------------------------------
# Main engine
# ---------------------------------------------------------------------------

class CleanReviewer:
    """
    Scans a folder and returns a CleanProposal — does NOT modify anything.
    Call send_to_trash() separately with the approved paths.
    """

    def scan(self, folder: Path, *, recursive: bool = False) -> CleanProposal:
        """
        Scan *folder* and classify files into deletion candidates.
        Top-level only by default; pass recursive=True to walk subdirs.
        """
        if not folder.is_dir():
            raise ValueError(f"Not a directory: {folder}")

        proposal = CleanProposal(folder=folder)

        iter_files = folder.rglob("*") if recursive else folder.iterdir()

        for item in sorted(iter_files):
            if not item.is_file():
                continue

            candidate = self._classify(item)
            if candidate is not None:
                proposal.groups.setdefault(candidate.category, []).append(candidate)

        return proposal

    # ── Classification ──────────────────────────────────────────────────────

    def _classify(self, path: Path) -> CleanCandidate | None:
        name = path.name
        name_lower = name.lower()
        stem = path.stem
        stem_lower = stem.lower()
        ext = path.suffix.lower()

        try:
            size = path.stat().st_size
        except OSError:
            return None

        # ── System noise (check before junk so names take priority) ────────
        if name_lower in _SYSTEM_NOISE_NAMES:
            return CleanCandidate(path, "system_noise",
                                  f"system file: {name}", size)

        # ── Junk extensions ─────────────────────────────────────────────────
        if ext in _JUNK_EXTENSIONS:
            return CleanCandidate(path, "junk",
                                  f"junk extension: {ext}", size)

        # ── Temp prefixes / suffixes ─────────────────────────────────────────
        for pfx in _TEMP_PREFIXES:
            if name.startswith(pfx):
                return CleanCandidate(path, "junk",
                                      f"temp prefix: {pfx}…", size)
        for sfx in _TEMP_SUFFIXES:
            if name.endswith(sfx):
                return CleanCandidate(path, "junk",
                                      f"temp suffix: …{sfx}", size)

        # ── Empty file ───────────────────────────────────────────────────────
        if size == 0:
            return CleanCandidate(path, "empty_file",
                                  "0 bytes", size)

        # ── Thumbnail ────────────────────────────────────────────────────────
        if size <= _THUMBNAIL_MAX_BYTES:
            for kw in _THUMBNAIL_KEYWORDS:
                if kw in stem_lower:
                    return CleanCandidate(path, "thumbnail",
                                          f"thumbnail keyword '{kw}', {size // 1024} KB", size)

        # ── Obvious duplicate copies ─────────────────────────────────────────
        dup_reason = _detect_copy_name(stem_lower, stem)
        if dup_reason:
            return CleanCandidate(path, "duplicate_copy", dup_reason, size)

        return None


# ---------------------------------------------------------------------------
# Recycle bin
# ---------------------------------------------------------------------------

def send_to_trash(paths: list[Path]) -> tuple[list[Path], list[tuple[Path, str]]]:
    """
    Move *paths* to the OS recycle bin via send2trash.
    Returns (succeeded, [(path, error_str), …]).
    """
    try:
        from send2trash import send2trash as _trash
    except ImportError:
        raise ImportError(
            "send2trash is not installed. Run: pip install send2trash"
        )

    succeeded: list[Path] = []
    failed: list[tuple[Path, str]] = []

    for p in paths:
        try:
            _trash(str(p))
            succeeded.append(p)
        except Exception as exc:
            failed.append((p, str(exc)))

    return succeeded, failed


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _detect_copy_name(stem_lower: str, stem: str) -> str | None:
    """Return a human reason string if *stem* looks like a copy, else None."""
    if _RE_NUMBERED_COPY.match(stem):
        return f"numbered copy: '{stem}'"
    if _RE_DASH_COPY.match(stem):
        return f"'- Copy' suffix: '{stem}'"
    if _RE_COPY_OF.match(stem):
        return f"'Copy of …' prefix: '{stem}'"
    if _RE_SUFFIX_COPY.match(stem):
        return f"copy/backup suffix: '{stem}'"
    return None
