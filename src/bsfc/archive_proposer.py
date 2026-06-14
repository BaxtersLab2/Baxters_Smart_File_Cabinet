"""Archive Proposer — find stale files/folders and zip them to the cabinet.

Workflow:
    1. Scan a target folder's top-level items (files + subfolders).
    2. Compute "last touched" = max(mtime, atime) for each item.
       For folders, recursively find the most-recent mtime of any child.
    3. Group items by age bracket relative to a user-chosen threshold.
    4. Present proposals — user approves individual items.
    5. zip_item() zips each approved item into:
           cabinet_dir/archive/YYYY-MM/<item_name>.zip
       and writes a catalog entry to the CSV index.

Age brackets (for display grouping):
    "over 3 years"    ≥ 3 years
    "1–3 years"       ≥ 1 year, < 3 years
    "6–12 months"     ≥ 6 months, < 1 year
    "3–6 months"      ≥ 3 months, < 6 months   (only shown if threshold ≤ 3 months)
"""

from __future__ import annotations

import csv
import datetime
import os
import zipfile
from dataclasses import dataclass, field
from pathlib import Path


# ---------------------------------------------------------------------------
# Thresholds (days) — map from UI label to day count
# ---------------------------------------------------------------------------

THRESHOLD_OPTIONS: dict[str, int] = {
    "3 months":  90,
    "6 months":  180,
    "1 year":    365,
    "2 years":   730,
    "3 years":   1095,
}

# Age bracket boundaries (days) — largest first for matching
_BRACKETS: list[tuple[int, str]] = [
    (365 * 3, "3+ years old"),
    (365,     "1–3 years old"),
    (180,     "6–12 months old"),
    (90,      "3–6 months old"),
    (0,       "Less than 3 months"),
]


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------

@dataclass
class ArchiveCandidate:
    path: Path
    is_dir: bool
    last_touched: datetime.datetime   # most-recent mtime/atime
    size_bytes: int                   # total size (recursive for dirs)
    age_days: int
    bracket: str

    @property
    def size_str(self) -> str:
        b = self.size_bytes
        if b < 1024:
            return f"{b} B"
        if b < 1024 ** 2:
            return f"{b / 1024:.1f} KB"
        if b < 1024 ** 3:
            return f"{b / 1024 ** 2:.1f} MB"
        return f"{b / 1024 ** 3:.1f} GB"

    @property
    def last_touched_str(self) -> str:
        return self.last_touched.strftime("%Y-%m-%d")

    @property
    def type_icon(self) -> str:
        return "📁" if self.is_dir else "📄"


@dataclass
class ArchiveProposal:
    folder: Path
    threshold_days: int
    groups: dict[str, list[ArchiveCandidate]] = field(default_factory=dict)
    # bracket label → candidates, ordered oldest-first within each bracket

    @property
    def total(self) -> int:
        return sum(len(v) for v in self.groups.values())

    @property
    def total_bytes(self) -> int:
        return sum(c.size_bytes for v in self.groups.values() for c in v)

    def has_candidates(self) -> bool:
        return self.total > 0

    def size_str(self) -> str:
        b = self.total_bytes
        if b < 1024 ** 2:
            return f"{b / 1024:.1f} KB"
        if b < 1024 ** 3:
            return f"{b / 1024 ** 2:.1f} MB"
        return f"{b / 1024 ** 3:.1f} GB"


# ---------------------------------------------------------------------------
# Archive result
# ---------------------------------------------------------------------------

@dataclass
class ArchiveResult:
    candidate: ArchiveCandidate
    zip_path: Path
    catalog_row_written: bool = False
    error: str = ""

    @property
    def success(self) -> bool:
        return not self.error


# ---------------------------------------------------------------------------
# Main engine
# ---------------------------------------------------------------------------

class ArchiveProposer:
    """
    Scans a folder, proposes stale items.  Does NOT modify anything until
    zip_item() is called explicitly.
    """

    def scan(self, folder: Path, threshold_days: int) -> ArchiveProposal:
        """
        Scan top-level items in *folder*.  Items whose last-touched date is
        older than *threshold_days* are included in the proposal, grouped by
        age bracket.
        """
        if not folder.is_dir():
            raise ValueError(f"Not a directory: {folder}")

        now = datetime.datetime.now()
        cutoff = now - datetime.timedelta(days=threshold_days)

        proposal = ArchiveProposal(folder=folder, threshold_days=threshold_days)

        for item in sorted(folder.iterdir()):
            if item.name.startswith("."):
                continue  # skip hidden

            try:
                last_touched, size = _item_stats(item)
            except OSError:
                continue

            if last_touched >= cutoff:
                continue  # recently used — skip

            age_days = (now - last_touched).days
            bracket = _age_bracket(age_days)

            candidate = ArchiveCandidate(
                path=item,
                is_dir=item.is_dir(),
                last_touched=last_touched,
                size_bytes=size,
                age_days=age_days,
                bracket=bracket,
            )
            proposal.groups.setdefault(bracket, []).append(candidate)

        # Sort each bracket oldest-first
        for lst in proposal.groups.values():
            lst.sort(key=lambda c: c.last_touched)

        # Sort brackets by age (oldest bracket first)
        bracket_order = [b for _, b in _BRACKETS]
        proposal.groups = {
            k: proposal.groups[k]
            for k in bracket_order
            if k in proposal.groups
        }

        return proposal

    def zip_item(
        self,
        candidate: ArchiveCandidate,
        cabinet_dir: Path,
        csv_index_path: Path | None = None,
    ) -> ArchiveResult:
        """
        Zip *candidate* (file or folder tree) into:
            cabinet_dir/archive/YYYY-MM/<name>.zip

        Writes a catalog row to *csv_index_path* if provided.
        Does NOT delete the original.
        """
        now = datetime.datetime.now()
        dest_dir = cabinet_dir / "archive" / now.strftime("%Y-%m")
        dest_dir.mkdir(parents=True, exist_ok=True)

        stem = _safe_name(candidate.path.name)
        zip_path = dest_dir / f"{stem}.zip"
        # Avoid clobber
        if zip_path.exists():
            zip_path = dest_dir / f"{stem}_{now.strftime('%H%M%S')}.zip"

        try:
            with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
                if candidate.is_dir:
                    for root, _dirs, files in os.walk(candidate.path):
                        for fname in files:
                            fpath = Path(root) / fname
                            arcname = fpath.relative_to(candidate.path.parent)
                            zf.write(fpath, arcname=str(arcname))
                else:
                    zf.write(candidate.path, arcname=candidate.path.name)
        except Exception as exc:
            return ArchiveResult(candidate=candidate, zip_path=zip_path,
                                 error=str(exc))

        # Catalog entry
        catalog_written = False
        if csv_index_path is not None:
            try:
                _write_catalog_row(candidate, zip_path, csv_index_path, now)
                catalog_written = True
            except Exception:
                pass   # don't fail the archive just because of catalog write

        return ArchiveResult(
            candidate=candidate,
            zip_path=zip_path,
            catalog_row_written=catalog_written,
        )


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _item_stats(item: Path) -> tuple[datetime.datetime, int]:
    """Return (last_touched, total_size_bytes) for a file or directory."""
    if item.is_file():
        st = item.stat()
        last = max(st.st_mtime, st.st_atime)
        return datetime.datetime.fromtimestamp(last), st.st_size

    # Directory — walk to find newest child mtime and total size
    latest = 0.0
    total = 0
    for root, _dirs, files in os.walk(item):
        for fname in files:
            try:
                fst = (Path(root) / fname).stat()
                ts = max(fst.st_mtime, fst.st_atime)
                if ts > latest:
                    latest = ts
                total += fst.st_size
            except OSError:
                pass

    # If empty dir, fall back to the dir's own mtime
    if latest == 0.0:
        st = item.stat()
        latest = max(st.st_mtime, st.st_atime)

    return datetime.datetime.fromtimestamp(latest), total


def _age_bracket(age_days: int) -> str:
    for min_days, label in _BRACKETS:
        if age_days >= min_days:
            return label
    return "Less than 3 months"


def _safe_name(name: str) -> str:
    """Strip characters unsafe in filenames."""
    import re
    return re.sub(r'[<>:"/\\|?*]', "_", name)[:100]


def _write_catalog_row(
    candidate: ArchiveCandidate,
    zip_path: Path,
    csv_path: Path,
    now: datetime.datetime,
) -> None:
    """Append one row per archived item to the CSV index."""
    try:
        from bsfc.metadata_normalizer import CSV_COLUMNS
    except ImportError:
        CSV_COLUMNS = [
            "file_name", "file_path", "file_type", "tags", "loader_version",
            "timestamp", "duplicate_status", "junk_status", "library_path",
            "timeline_bucket", "last_action", "last_action_timestamp",
            "processing_notes", "cabinet_location", "file_size_bytes",
        ]

    write_header = not csv_path.exists() or csv_path.stat().st_size == 0
    csv_path.parent.mkdir(parents=True, exist_ok=True)

    row = {col: "" for col in CSV_COLUMNS}
    row.update({
        "file_name":               candidate.path.name,
        "file_path":               str(candidate.path.resolve()),
        "file_type":               "folder" if candidate.is_dir else "file",
        "timestamp":               now.strftime("%Y-%m-%d %H:%M:%S"),
        "last_action":             "zip_archive",
        "last_action_timestamp":   now.isoformat(timespec="seconds"),
        "cabinet_location":        str(zip_path.resolve()),
        "file_size_bytes":         str(candidate.size_bytes),
        "processing_notes":        f"archived after {candidate.age_days} days idle",
    })

    with csv_path.open("a", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=CSV_COLUMNS, extrasaction="ignore")
        if write_header:
            writer.writeheader()
        writer.writerow(row)
