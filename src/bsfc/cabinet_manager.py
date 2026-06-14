"""Cabinet Manager — zip-and-file actions with location tracking (C-9)."""

from __future__ import annotations

import csv
import datetime
import shutil
import zipfile
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from bsfc.config import BSFCConfig
    from bsfc.logger import BSFCLogger
    from bsfc.metadata_normalizer import MetadataNormalizer


class CabinetManager:
    """
    Manages the physical cabinet (9_cabinet/).

    Cabinet layout:
        9_cabinet/
            YYYY/                       ← year filed
                <label>.zip             ← named archive
            README.txt                  ← auto-generated index of all zips

    After zipping, `cabinet_location` is written back to the CSV index via
    MetadataNormalizer.update_index() so the ODS export can reference it.

    cabinet_location format:
        9_cabinet/YYYY/<label>.zip[<filename>]
    """

    def __init__(
        self,
        config: "BSFCConfig",
        logger: "BSFCLogger",
        normalizer: "MetadataNormalizer",
    ) -> None:
        self._config = config
        self._logger = logger
        self._normalizer = normalizer

    # ── Public API ─────────────────────────────────────────────────────────

    def zip_and_file(
        self,
        files: list[Path],
        label: str,
        move: bool = False,
    ) -> Path:
        """
        Zip *files* into ``9_cabinet/YYYY/<label>.zip``.

        Parameters
        ----------
        files : list[Path]
            Files to include in the archive.
        label : str
            Archive name (without .zip). Sanitised for filesystem safety.
        move : bool
            If True, delete originals after successful zip.  Default False.

        Returns
        -------
        Path
            Absolute path to the created zip file.
        """
        label = _safe_label(label)
        year = datetime.datetime.now().strftime("%Y")
        dest_dir = self._config.cabinet_dir / year
        dest_dir.mkdir(parents=True, exist_ok=True)

        # Avoid clobbering existing archives
        zip_path = dest_dir / f"{label}.zip"
        if zip_path.exists():
            ts = datetime.datetime.now().strftime("%H%M%S")
            zip_path = dest_dir / f"{label}_{ts}.zip"

        valid_files = [f for f in files if Path(f).is_file()]
        if not valid_files:
            raise FileNotFoundError("No valid files to archive.")

        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
            for fp in valid_files:
                fp = Path(fp)
                zf.write(fp, arcname=fp.name)

        # Write cabinet_location back to CSV index for each file
        relative_zip = zip_path.relative_to(self._config.project_root)
        for fp in valid_files:
            fp = Path(fp)
            location = f"{relative_zip}[{fp.name}]"
            self._normalizer.update_index(
                str(fp.resolve()),
                {
                    "cabinet_location": location,
                    "last_action": "zip_and_file",
                    "last_action_timestamp": datetime.datetime.now().isoformat(
                        timespec="seconds"
                    ),
                },
            )

        if move:
            for fp in valid_files:
                try:
                    Path(fp).unlink()
                    self._logger.log_action(
                        "cabinet_manager", "deleted_original", str(fp), str(zip_path)
                    )
                except OSError as exc:
                    self._logger.log_action(
                        "cabinet_manager", "delete_failed", str(fp), str(exc)
                    )

        self._logger.log_action(
            "cabinet_manager", "zip_and_file", str(zip_path),
            f"{len(valid_files)} file(s) archived"
        )
        self._update_cabinet_readme()
        return zip_path

    def list_cabinet(self) -> list[dict]:
        """
        Return a sorted list of all zips in the cabinet.

        Each entry::
            {
                "zip_path": str,           ← relative to project root
                "label": str,
                "year": str,
                "size_bytes": int,
                "created": str,            ← ISO 8601
                "contents": list[str],     ← filenames inside the zip
            }
        """
        cabinet = self._config.cabinet_dir
        if not cabinet.exists():
            return []

        entries = []
        for zip_path in sorted(cabinet.rglob("*.zip")):
            try:
                stat = zip_path.stat()
                with zipfile.ZipFile(zip_path, "r") as zf:
                    contents = zf.namelist()
                entries.append(
                    {
                        "zip_path": str(
                            zip_path.relative_to(self._config.project_root)
                        ),
                        "label": zip_path.stem,
                        "year": zip_path.parent.name,
                        "size_bytes": stat.st_size,
                        "created": datetime.datetime.fromtimestamp(
                            stat.st_ctime
                        ).isoformat(timespec="seconds"),
                        "contents": contents,
                    }
                )
            except Exception as exc:
                self._logger.log_action(
                    "cabinet_manager", "list_error", str(zip_path), str(exc)
                )
        return entries

    def delete_duplicate_keep_newest(
        self,
        primary: Path,
        duplicate: Path,
    ) -> Path:
        """
        Compare mtime of primary vs duplicate.  Move the *older* one to
        4_duplicate_resolver/quarantine/ and return the path of the kept file.
        Updates CSV index: duplicate row gets last_action=quarantined.
        """
        primary = Path(primary)
        duplicate = Path(duplicate)

        try:
            p_mtime = primary.stat().st_mtime
            d_mtime = duplicate.stat().st_mtime
        except OSError as exc:
            raise FileNotFoundError(str(exc)) from exc

        older, newer = (primary, duplicate) if p_mtime < d_mtime else (duplicate, primary)

        quarantine = self._config.duplicate_quarantine
        quarantine.mkdir(parents=True, exist_ok=True)
        dest = quarantine / older.name
        if dest.exists():
            dest = quarantine / f"{older.stem}_{int(older.stat().st_mtime)}{older.suffix}"

        shutil.move(str(older), str(dest))

        self._normalizer.update_index(
            str(older.resolve()),
            {
                "duplicate_status": "quarantined",
                "last_action": "keep_newest",
                "last_action_timestamp": datetime.datetime.now().isoformat(
                    timespec="seconds"
                ),
                "processing_notes": f"kept: {newer.name}",
            },
        )
        self._logger.log_action(
            "cabinet_manager", "keep_newest", str(newer), f"quarantined: {older}"
        )
        return newer

    # ── Private ────────────────────────────────────────────────────────────

    def _update_cabinet_readme(self) -> None:
        """Regenerate 9_cabinet/README.txt — a plain-text directory."""
        entries = self.list_cabinet()
        readme = self._config.cabinet_dir / "README.txt"
        lines = [
            "BSFC Cabinet Directory",
            "=" * 40,
            f"Generated: {datetime.datetime.now().isoformat(timespec='seconds')}",
            f"Total archives: {len(entries)}",
            "",
        ]
        for e in entries:
            lines.append(f"[{e['year']}] {e['label']}.zip  ({_human_size(e['size_bytes'])})")
            lines.append(f"  Created: {e['created']}")
            lines.append(f"  Contents ({len(e['contents'])}):")
            for name in e["contents"]:
                lines.append(f"    • {name}")
            lines.append("")

        readme.write_text("\n".join(lines), encoding="utf-8")


# ── Helpers ────────────────────────────────────────────────────────────────

def _safe_label(label: str) -> str:
    """Strip characters unsafe for filenames."""
    import re
    label = label.strip().replace(" ", "_")
    label = re.sub(r"[^\w\-.]", "", label)
    return label[:80] or "archive"


def _human_size(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"
