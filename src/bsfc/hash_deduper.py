"""Hash-based duplicate finder.

Algorithm:
    1. Collect all files under the given folder(s).
    2. Group by file size — any size that appears only once can't be a duplicate.
    3. For each size-group with 2+ files, compute SHA-256 (first 64 KB for speed,
       then full file if the fast hash collides) and group by full hash.
    4. Return groups where 2+ files share the same hash — true byte-for-byte duplicates.

This means zero false positives and O(n) hash work only on likely-duplicate pairs.
"""

from __future__ import annotations

import hashlib
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------

@dataclass
class DuplicateGroup:
    """A set of files that are byte-for-byte identical."""
    file_hash: str          # full SHA-256 hex digest
    size: int               # bytes (same for all members)
    paths: list[Path]       # oldest-mtime first (index 0 = "keep" suggestion)

    def wasted_bytes(self) -> int:
        """Bytes that could be reclaimed by removing all but one copy."""
        return self.size * (len(self.paths) - 1)


@dataclass
class DuplicateProposal:
    groups: list[DuplicateGroup] = field(default_factory=list)

    @property
    def total_groups(self) -> int:
        return len(self.groups)

    @property
    def total_duplicates(self) -> int:
        """Total extra copies (not counting the kept original)."""
        return sum(len(g.paths) - 1 for g in self.groups)

    def wasted_bytes(self) -> int:
        return sum(g.wasted_bytes() for g in self.groups)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_PARTIAL_SIZE = 64 * 1024  # 64 KB for fast pre-hash


def _hash_partial(path: Path) -> str | None:
    """SHA-256 of first 64 KB. Returns None on IO error."""
    h = hashlib.sha256()
    try:
        with path.open("rb") as fh:
            h.update(fh.read(_PARTIAL_SIZE))
        return h.hexdigest()
    except OSError:
        return None


def _hash_full(path: Path) -> str | None:
    """Full SHA-256. Returns None on IO error."""
    h = hashlib.sha256()
    try:
        with path.open("rb") as fh:
            while chunk := fh.read(65536):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return None


def _fmt_size(n: int) -> str:
    if n < 1024:
        return f"{n} B"
    for unit in ("KB", "MB", "GB", "TB"):
        n /= 1024.0
        if n < 1024 or unit == "TB":
            return f"{n:.1f} {unit}"
    return str(n)


# ---------------------------------------------------------------------------
# Main engine
# ---------------------------------------------------------------------------

class HashDeduper:
    """Find byte-for-byte duplicate files inside one or more folder trees."""

    def scan(
        self,
        roots: list[Path],
        recursive: bool = True,
        min_size: int = 1,
        on_progress: Callable[[int, int], None] | None = None,
    ) -> DuplicateProposal:
        """
        Parameters
        ----------
        roots       : one or more directories to scan
        recursive   : if False, only top-level files are checked
        min_size    : skip files smaller than this many bytes (default 1 = skip 0-byte)
        on_progress : callback(files_done, files_total)
        """
        # 1. Collect all files
        all_files: list[Path] = []
        for root in roots:
            if not root.is_dir():
                continue
            if recursive:
                all_files.extend(p for p in root.rglob("*") if p.is_file())
            else:
                all_files.extend(p for p in root.iterdir() if p.is_file())

        # 2. Group by size — fast, no hashing needed
        by_size: dict[int, list[Path]] = defaultdict(list)
        for p in all_files:
            try:
                sz = p.stat().st_size
                if sz >= min_size:
                    by_size[sz].append(p)
            except OSError:
                pass

        # Candidates are sizes with 2+ files
        candidates: list[list[Path]] = [ps for ps in by_size.values() if len(ps) > 1]
        total_candidate_files = sum(len(g) for g in candidates)
        done = 0

        # 3. Partial hash to narrow down further
        groups: list[DuplicateGroup] = []
        for size_group in candidates:
            by_partial: dict[str, list[Path]] = defaultdict(list)
            for p in size_group:
                ph = _hash_partial(p)
                if ph is not None:
                    by_partial[ph].append(p)
                done += 1
                if on_progress:
                    on_progress(done, total_candidate_files)

            # 4. Full hash only for partial-hash collisions
            for partial_paths in by_partial.values():
                if len(partial_paths) < 2:
                    continue
                by_full: dict[str, list[Path]] = defaultdict(list)
                for p in partial_paths:
                    fh = _hash_full(p)
                    if fh is not None:
                        by_full[fh].append(p)

                for full_hash, paths in by_full.items():
                    if len(paths) < 2:
                        continue
                    # Sort oldest mtime first — oldest = "original" suggestion
                    try:
                        paths.sort(key=lambda p: p.stat().st_mtime)
                    except OSError:
                        pass
                    groups.append(DuplicateGroup(
                        file_hash=full_hash,
                        size=size_group[0].stat().st_size if size_group else 0,
                        paths=paths,
                    ))

        # Sort groups largest-waste first
        groups.sort(key=lambda g: g.wasted_bytes(), reverse=True)
        return DuplicateProposal(groups=groups)
