"""Folder Organizer — in-place sort by file type (primary SFC workflow).

Workflow:
    1. Scan a target folder.
    2. Group every file by type (audio, images, video, etc.).
    3. Create subfolders named  "<folder_name> <type_label>"  inside the folder.
    4. Move files into the matching subfolder.
    5. Catalog every file seen (moved or not) into the CSV index.

Source-code detection fires a warning before any move.
"""

from __future__ import annotations

import csv
import datetime
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

# ---------------------------------------------------------------------------
# Type → extensions map  (extend freely)
# ---------------------------------------------------------------------------

TYPE_EXTENSIONS: dict[str, set[str]] = {
    "audio":        {".wav", ".mp3", ".flac", ".aac", ".ogg", ".m4a", ".aif",
                     ".aiff", ".opus", ".wma", ".mid", ".midi", ".stems"},
    "images":       {".jpg", ".jpeg", ".png", ".gif", ".bmp", ".tiff", ".tif",
                     ".webp", ".svg", ".heic", ".heif", ".raw", ".cr2", ".nef"},
    "video":        {".mp4", ".avi", ".mkv", ".mov", ".wmv", ".flv", ".webm",
                     ".m4v", ".mpg", ".mpeg", ".3gp"},
    "documents":    {".txt", ".pdf", ".doc", ".docx", ".rtf", ".odt", ".md",
                     ".pages", ".tex"},
    "spreadsheets": {".xls", ".xlsx", ".ods", ".csv", ".numbers"},
    "presentations":{".ppt", ".pptx", ".key", ".odp"},
    "code":         {".py", ".js", ".ts", ".rs", ".go", ".java", ".cpp", ".c",
                     ".h", ".cs", ".php", ".rb", ".swift", ".kt", ".lua",
                     ".sh", ".bat", ".ps1", ".html", ".css", ".json", ".toml",
                     ".yaml", ".yml", ".xml"},
    "archives":     {".zip", ".tar", ".gz", ".bz2", ".7z", ".rar", ".xz"},
    "project_notes":{".md"},   # .md gets priority-checked for project notes
    "fonts":        {".ttf", ".otf", ".woff", ".woff2"},
}

# Extensions that appear in multiple groups → type resolved by first match above.
# project_notes is intentionally checked separately (see _classify).

# ---------------------------------------------------------------------------
# Source-code detection
# ---------------------------------------------------------------------------

SOURCE_CODE_SIGNATURES: dict[str, str] = {
    "Cargo.toml":       "Rust",
    "package.json":     "Node.js / JavaScript",
    "pyproject.toml":   "Python",
    "setup.py":         "Python",
    "requirements.txt": "Python",
    "CMakeLists.txt":   "C / C++",
    "pom.xml":          "Java (Maven)",
    "build.gradle":     "Java (Gradle)",
    "go.mod":           "Go",
    "Makefile":         "Make / C / C++",
}

# Presence of .git dir is also a strong signal
_GIT_DIR = ".git"


@dataclass
class SourceCodeRisk:
    detected: bool
    signatures: list[str] = field(default_factory=list)  # "Cargo.toml (Rust)", …
    has_git: bool = False

    def summary(self) -> str:
        parts = list(self.signatures)
        if self.has_git:
            parts.append(".git (version-controlled repo)")
        return "\n".join(f"  • {p}" for p in parts)


# ---------------------------------------------------------------------------
# Scan result
# ---------------------------------------------------------------------------

@dataclass
class ScanResult:
    folder: Path
    groups: dict[str, list[Path]]   # type_label → list of files
    unknown: list[Path]             # files with unrecognised extensions
    source_risk: SourceCodeRisk
    total_files: int = 0

    def __post_init__(self) -> None:
        self.total_files = (
            sum(len(v) for v in self.groups.values()) + len(self.unknown)
        )

    def has_files(self) -> bool:
        return self.total_files > 0

    def preview_lines(self) -> list[str]:
        """Human-readable sort plan."""
        lines: list[str] = []
        folder_name = self.folder.name
        for label, files in sorted(self.groups.items()):
            dest = f"{folder_name} {label}/"
            lines.append(f"[{label}] → {dest}  ({len(files)} file(s))")
        if self.unknown:
            lines.append(f"[other] → {folder_name} other/  ({len(self.unknown)} file(s))")
        return lines


# ---------------------------------------------------------------------------
# Organize result
# ---------------------------------------------------------------------------

@dataclass
class OrganizeResult:
    folder: Path
    moved: list[tuple[Path, Path]]      # (source, destination)
    skipped: list[Path]                 # files that could not be moved
    collisions: list[tuple[str, str]]   # (original_name, renamed_to) — name conflicts resolved
    dry_run: bool = False

    @property
    def total_moved(self) -> int:
        return len(self.moved)

    @property
    def total_skipped(self) -> int:
        return len(self.skipped)


# ---------------------------------------------------------------------------
# Files that should never be moved (project anchors, config roots)
# ---------------------------------------------------------------------------

IGNORE_FILENAMES: frozenset[str] = frozenset({
    # Version control / project roots
    ".gitignore", ".gitattributes", ".git",
    # Python projects
    "pyproject.toml", "setup.py", "setup.cfg", "requirements.txt",
    "requirements-dev.txt", "MANIFEST.in", "tox.ini", "pytest.ini",
    # Node / JavaScript
    "package.json", "package-lock.json", "yarn.lock", "pnpm-lock.yaml",
    ".npmrc", ".nvmrc",
    # Rust
    "Cargo.toml", "Cargo.lock",
    # C / C++ / CMake
    "CMakeLists.txt", "Makefile", "makefile",
    # Java / JVM
    "pom.xml", "build.gradle", "build.gradle.kts", "gradlew", "gradlew.bat",
    # Go
    "go.mod", "go.sum",
    # Generic project docs (keep in place)
    "README.md", "README.txt", "README", "LICENSE", "LICENSE.txt",
    "CHANGELOG.md", "CONTRIBUTING.md", "AUTHORS",
    # Environment / CI
    ".env", ".env.example", "Dockerfile", "docker-compose.yml",
    "docker-compose.yaml", ".dockerignore",
})


# ---------------------------------------------------------------------------
# Core engine
# ---------------------------------------------------------------------------

class FolderOrganizer:
    """
    In-place folder sort.  Does NOT depend on BSFCConfig — it operates on any
    arbitrary folder the user points at.  Optionally catalogs via MetadataNormalizer.
    """

    def scan(self, folder: Path, *, ignore_patterns: set[str] | None = None) -> ScanResult:
        """
        Read the top level of *folder* and group files by type.
        Does not recurse into subfolders so existing subfolders are untouched.

        Parameters
        ----------
        ignore_patterns : extra filename/glob stems to skip, e.g. {"*.log", "temp*"}.
            Simple prefix/suffix wildcard (* only at start or end) is supported.
            Filenames in IGNORE_FILENAMES are always skipped.
        """
        if not folder.is_dir():
            raise ValueError(f"Not a directory: {folder}")

        groups: dict[str, list[Path]] = {}
        unknown: list[Path] = []
        extra_ignores: set[str] = ignore_patterns or set()

        for item in sorted(folder.iterdir()):
            if item.is_dir():
                continue  # leave existing subfolders alone
            if item.name.startswith("."):
                continue  # skip hidden files
            if item.name in IGNORE_FILENAMES:
                continue  # project anchor files — never move
            if _matches_any(item.name, extra_ignores):
                continue  # user-defined ignore patterns

            label = _classify(item)
            if label is None:
                unknown.append(item)
            else:
                groups.setdefault(label, []).append(item)

        source_risk = _detect_source_code(folder)
        return ScanResult(folder=folder, groups=groups, unknown=unknown,
                          source_risk=source_risk)

    def organize(
        self,
        scan: ScanResult,
        *,
        dry_run: bool = False,
        on_progress: Callable[[str], None] | None = None,
    ) -> OrganizeResult:
        """
        Execute the plan in *scan*.  Creates subfolders and moves files.
        If *dry_run* is True, nothing is written — only the result is returned.
        """
        folder = scan.folder
        folder_name = folder.name
        moved: list[tuple[Path, Path]] = []
        skipped: list[Path] = []
        collisions: list[tuple[str, str]] = []

        all_groups: dict[str, list[Path]] = dict(scan.groups)
        if scan.unknown:
            all_groups["other"] = scan.unknown

        for label, files in all_groups.items():
            subfolder_name = f"{folder_name} {label}"
            dest_dir = folder / subfolder_name

            if not dry_run:
                dest_dir.mkdir(exist_ok=True)

            for src in files:
                dest = dest_dir / src.name
                resolved = _resolve_name_collision(dest)
                if resolved != dest:
                    collisions.append((src.name, resolved.name))
                    if on_progress:
                        on_progress(
                            f"  RENAME {src.name} → {resolved.name} (collision)"
                        )
                dest = resolved
                if on_progress:
                    on_progress(f"{'[dry] ' if dry_run else ''}→ {subfolder_name}/{dest.name}")
                if not dry_run:
                    try:
                        shutil.move(str(src), str(dest))
                        moved.append((src, dest))
                    except OSError as exc:
                        skipped.append(src)
                        if on_progress:
                            on_progress(f"  SKIP {src.name}: {exc}")
                else:
                    moved.append((src, dest))

        return OrganizeResult(folder=folder, moved=moved, skipped=skipped,
                              collisions=collisions, dry_run=dry_run)

    def catalog(
        self,
        scan: ScanResult,
        csv_path: Path,
        source_label: str = "folder_scan",
    ) -> int:
        """
        Append every file found in *scan* to the CSV catalog at *csv_path*.
        Existing entries are not touched.  Returns number of rows written.
        """
        from bsfc.metadata_normalizer import CSV_COLUMNS

        existing_paths: set[str] = set()
        if csv_path.exists():
            with csv_path.open(newline="", encoding="utf-8") as fh:
                reader = csv.DictReader(fh)
                for row in reader:
                    existing_paths.add(row.get("file_path", ""))

        now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        all_files: list[Path] = []
        for files in scan.groups.values():
            all_files.extend(files)
        all_files.extend(scan.unknown)

        written = 0
        csv_path.parent.mkdir(parents=True, exist_ok=True)
        write_header = not csv_path.exists() or csv_path.stat().st_size == 0

        with csv_path.open("a", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=CSV_COLUMNS, extrasaction="ignore")
            if write_header:
                writer.writeheader()

            for fp in all_files:
                fp_str = str(fp.resolve())
                if fp_str in existing_paths:
                    continue
                label = _classify(fp) or "other"
                size = fp.stat().st_size if fp.exists() else 0
                row = {col: "" for col in CSV_COLUMNS}
                row.update({
                    "file_name":           fp.name,
                    "file_path":           fp_str,
                    "file_type":           label,
                    "timestamp":           now,
                    "last_action":         source_label,
                    "last_action_timestamp": now,
                    "file_size_bytes":     str(size),
                    "duplicate_status":    "unchecked",
                    "junk_status":         "unchecked",
                })
                writer.writerow(row)
                written += 1

        return written


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _matches_any(name: str, patterns: set[str]) -> bool:
    """Simple wildcard match — supports leading and/or trailing * only."""
    nl = name.lower()
    for pat in patterns:
        p = pat.strip().lower()
        if not p:
            continue
        if p.startswith("*") and p.endswith("*"):
            if p[1:-1] in nl:
                return True
        elif p.startswith("*"):
            if nl.endswith(p[1:]):
                return True
        elif p.endswith("*"):
            if nl.startswith(p[:-1]):
                return True
        else:
            if nl == p:
                return True
    return False


def _classify(path: Path) -> str | None:
    """Return the type label for *path*, or None for unknown."""
    ext = path.suffix.lower()
    # project_notes: .md files whose name contains note/summary keywords
    if ext == ".md":
        stem_lower = path.stem.lower()
        if any(kw in stem_lower for kw in ("note", "notes", "summary", "readme",
                                            "plan", "brief", "log", "journal")):
            return "project_notes"
    for label, extensions in TYPE_EXTENSIONS.items():
        if label == "project_notes":
            continue  # handled above
        if ext in extensions:
            return label
    return None


def _detect_source_code(folder: Path) -> SourceCodeRisk:
    signatures: list[str] = []
    has_git = (folder / _GIT_DIR).is_dir()

    for sig_file, language in SOURCE_CODE_SIGNATURES.items():
        if (folder / sig_file).exists():
            signatures.append(f"{sig_file} ({language})")

    detected = bool(signatures) or has_git
    return SourceCodeRisk(detected=detected, signatures=signatures, has_git=has_git)


def _resolve_name_collision(dest: Path) -> Path:
    """If *dest* already exists, append _2, _3, … to the stem."""
    if not dest.exists():
        return dest
    stem = dest.stem
    suffix = dest.suffix
    parent = dest.parent
    counter = 2
    while True:
        candidate = parent / f"{stem}_{counter}{suffix}"
        if not candidate.exists():
            return candidate
        counter += 1
