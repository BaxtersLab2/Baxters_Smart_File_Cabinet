"""Backup & Catalog engine — copies a folder to an external drive and logs what was backed up."""

from __future__ import annotations

import csv
import math
import shutil
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------

@dataclass
class BackupFile:
    source: Path
    dest: Path
    size: int          # bytes
    mtime: float       # source mtime (epoch)
    status: str        # "copied" | "skipped" | "error"
    error: str = ""


@dataclass
class BackupResult:
    files: list[BackupFile] = field(default_factory=list)
    copied: int = 0
    skipped: int = 0
    errors: int = 0
    catalog_path: Path | None = None

    @property
    def total(self) -> int:
        return len(self.files)

    def bytes_copied(self) -> int:
        return sum(f.size for f in self.files if f.status == "copied")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _fmt_size(n: int) -> str:
    """Human-readable file size."""
    if n < 1024:
        return f"{n} B"
    for unit in ("KB", "MB", "GB", "TB"):
        n /= 1024.0
        if n < 1024 or unit == "TB":
            return f"{n:.1f} {unit}"
    return str(n)


def _is_unchanged(source: Path, dest: Path) -> bool:
    """True when dest exists and has same size and mtime (within 2 s)."""
    if not dest.exists():
        return False
    try:
        ss = source.stat()
        ds = dest.stat()
        return ss.st_size == ds.st_size and abs(ss.st_mtime - ds.st_mtime) < 2.0
    except OSError:
        return False


# ---------------------------------------------------------------------------
# Main engine
# ---------------------------------------------------------------------------

class BackupCataloger:
    """Copies all files from *source* into *dest*, mirroring folder structure."""

    # Catalog CSV columns
    _CATALOG_HEADERS = [
        "backup_date", "status", "source_path", "dest_path",
        "size_bytes", "size_human", "last_modified",
    ]

    def walk_files(self, source: Path) -> list[Path]:
        """Return sorted list of all files under *source* (recursive)."""
        return sorted(p for p in source.rglob("*") if p.is_file())

    def backup(
        self,
        source: Path,
        dest: Path,
        incremental: bool = True,
        catalog_path: Path | None = None,
        on_progress: Callable[[int, int, BackupFile], None] | None = None,
    ) -> BackupResult:
        """
        Copy *source* into *dest / source.name*, preserving folder structure.

        Parameters
        ----------
        source      : folder to back up
        dest        : root of the external drive / backup destination
        incremental : when True, skip files that exist unchanged at dest
        catalog_path: CSV file to append results to; None → no catalog written
        on_progress : callback(done, total, file_record) called after each file
        """
        result = BackupResult()
        backup_root = dest / source.name
        backup_root.mkdir(parents=True, exist_ok=True)

        all_files = self.walk_files(source)
        total = len(all_files)
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        catalog_rows: list[dict] = []

        for idx, src_file in enumerate(all_files):
            rel = src_file.relative_to(source)
            dst_file = backup_root / rel

            try:
                stat = src_file.stat()
                size = stat.st_size
                mtime = stat.st_mtime
                mtime_str = datetime.fromtimestamp(mtime).strftime("%Y-%m-%d %H:%M:%S")
            except OSError as exc:
                rec = BackupFile(
                    source=src_file, dest=dst_file,
                    size=0, mtime=0.0,
                    status="error", error=str(exc),
                )
                result.files.append(rec)
                result.errors += 1
                if on_progress:
                    on_progress(idx + 1, total, rec)
                continue

            if incremental and _is_unchanged(src_file, dst_file):
                rec = BackupFile(
                    source=src_file, dest=dst_file,
                    size=size, mtime=mtime, status="skipped",
                )
                result.files.append(rec)
                result.skipped += 1
            else:
                try:
                    dst_file.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(str(src_file), str(dst_file))
                    rec = BackupFile(
                        source=src_file, dest=dst_file,
                        size=size, mtime=mtime, status="copied",
                    )
                    result.files.append(rec)
                    result.copied += 1
                except Exception as exc:
                    rec = BackupFile(
                        source=src_file, dest=dst_file,
                        size=size, mtime=mtime,
                        status="error", error=str(exc),
                    )
                    result.files.append(rec)
                    result.errors += 1

            catalog_rows.append({
                "backup_date": now_str,
                "status": rec.status,
                "source_path": str(src_file),
                "dest_path": str(dst_file),
                "size_bytes": rec.size,
                "size_human": _fmt_size(rec.size),
                "last_modified": mtime_str if rec.mtime else "",
            })

            if on_progress:
                on_progress(idx + 1, total, rec)

        # Write catalog
        if catalog_path is not None and catalog_rows:
            catalog_path.parent.mkdir(parents=True, exist_ok=True)
            write_header = not catalog_path.exists() or catalog_path.stat().st_size == 0
            with catalog_path.open("a", newline="", encoding="utf-8") as fh:
                writer = csv.DictWriter(fh, fieldnames=self._CATALOG_HEADERS)
                if write_header:
                    writer.writeheader()
                writer.writerows(catalog_rows)
            result.catalog_path = catalog_path

        return result
