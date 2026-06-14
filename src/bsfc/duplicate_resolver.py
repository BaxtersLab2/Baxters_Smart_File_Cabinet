"""Duplicate Resolver — SHA-256 deduplication with 4-rule detection (E-2)."""

from __future__ import annotations

import difflib
import hashlib
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from bsfc.config import BSFCConfig, DUPLICATE_NAME_SIMILARITY_THRESHOLD
from bsfc.errors import DuplicateError, QuarantineError
from bsfc.logger import BSFCLogger


@dataclass
class DuplicateGroup:
    """A group of files suspected to be duplicates of each other."""
    primary: Path | None = None
    duplicates: list[Path] = field(default_factory=list)
    rule: str = ""
    confidence: float = 1.0

    # Keep backward compat alias
    @property
    def canonical(self) -> Path | None:
        return self.primary

    @property
    def reason(self) -> str:
        return self.rule


class DuplicateResolver:
    """
    Detects and resolves duplicate files using 4 detection rules (spec E-2):
      Rule 1 — HASH MATCH: identical SHA-256
      Rule 2 — SIZE + NAME SIMILARITY: same size AND filename similarity ≥ 0.85
      Rule 3 — METADATA SIMILARITY: type-specific field matching
      Rule 4 — EXTENSION-INDEPENDENT MATCH: placeholder for v1.0
    """

    def __init__(self, config: BSFCConfig, logger: BSFCLogger) -> None:
        self._config = config
        self._logger = logger
        # hash → canonical Path
        self._hash_registry: dict[str, Path] = {}
        # stem → {path, size, mtime, digest, metadata}
        self._name_registry: dict[str, dict] = {}

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def compute_hash(self, file_path: Path) -> str:
        """SHA-256 hash. Reads in 64KB chunks. Per spec E-2."""
        return _sha256(file_path)

    def name_similarity(self, name_a: str, name_b: str) -> float:
        """Levenshtein similarity via difflib.SequenceMatcher. Per spec E-2."""
        return difflib.SequenceMatcher(None, name_a.lower(), name_b.lower()).ratio()

    def register(self, file_path: Path, metadata: dict[str, Any]) -> None:
        """
        Register a file so future candidates can be compared against it.
        Does not raise; handles OSError internally.
        """
        try:
            digest = _sha256(file_path)
        except OSError:
            return

        try:
            stat = file_path.stat()
        except OSError:
            return

        stem_lower = file_path.stem.lower()

        self._hash_registry[digest] = file_path
        self._name_registry[stem_lower] = {
            "path": file_path,
            "size": stat.st_size,
            "mtime": stat.st_mtime,
            "digest": digest,
            "metadata": dict(metadata),
        }

    def check(self, candidate: Path) -> DuplicateGroup | None:
        """
        Check *candidate* against the registry using all 4 rules IN ORDER.
        Returns DuplicateGroup if a duplicate is found, otherwise None.
        Raises DuplicateError only when unable to hash the candidate.
        """
        try:
            digest = _sha256(candidate)
        except OSError as exc:
            raise DuplicateError(str(candidate), str(exc)) from exc

        try:
            cstat = candidate.stat()
        except OSError as exc:
            raise DuplicateError(str(candidate), str(exc)) from exc

        stem_lower = candidate.stem.lower()

        # Rule 1 — HASH MATCH (primary)
        if digest in self._hash_registry:
            canonical = self._hash_registry[digest]
            if canonical != candidate:
                return DuplicateGroup(
                    primary=canonical, duplicates=[candidate],
                    rule="hash_match", confidence=1.0
                )

        # Rule 2 — SIZE + NAME SIMILARITY
        for registered_stem, info in self._name_registry.items():
            if info["path"] == candidate:
                continue
            if info["size"] == cstat.st_size:
                sim = self.name_similarity(stem_lower, registered_stem)
                if sim >= DUPLICATE_NAME_SIMILARITY_THRESHOLD:
                    return DuplicateGroup(
                        primary=info["path"], duplicates=[candidate],
                        rule=f"size_name_similarity(sim={sim:.2f})",
                        confidence=sim,
                    )

        # Rule 3 — METADATA SIMILARITY (deferred — requires metadata param)
        # Handled via detect_duplicates() for batch processing

        # Rule 4 — EXTENSION-INDEPENDENT MATCH (v1.0 placeholder)
        for registered_stem, info in self._name_registry.items():
            if info["path"] == candidate:
                continue
            if info["digest"] == digest and info["path"].suffix != candidate.suffix:
                self._logger.log_action(
                    "duplicate_resolver", "potential_duplicate",
                    str(candidate), f"cross-format match with {info['path']}"
                )

        return None

    def detect_duplicates(self, metadata_records: list[dict]) -> list[dict]:
        """
        Applies all 4 rules IN ORDER to a batch of metadata records.
        Returns list of duplicate group dicts with:
          "primary", "duplicates", "rule", "confidence"
        Per spec E-2.
        """
        groups: list[dict] = []
        # Build hash map first
        hash_groups: dict[str, list[dict]] = {}
        for rec in metadata_records:
            fp = Path(rec.get("file_path", ""))
            if not fp.exists():
                continue
            try:
                h = _sha256(fp)
            except OSError:
                continue
            hash_groups.setdefault(h, []).append(rec)

        # Rule 1 — hash match groups
        for h, recs in hash_groups.items():
            if len(recs) >= 2:
                primary = recs[0]
                dupes = recs[1:]
                groups.append({
                    "primary": primary.get("file_path"),
                    "duplicates": [d.get("file_path") for d in dupes],
                    "rule": "hash_match",
                    "confidence": 1.0,
                })

        # Rule 2 — size + name similarity (for files not caught by Rule 1)
        caught = {r.get("file_path") for g in groups for r in
                  [{"file_path": g["primary"]}] + [{"file_path": d} for d in g["duplicates"]]}
        uncaught = [r for r in metadata_records if r.get("file_path") not in caught]
        for i, a in enumerate(uncaught):
            fp_a = Path(a.get("file_path", ""))
            if not fp_a.exists():
                continue
            try:
                sa = fp_a.stat().st_size
            except OSError:
                continue
            for b in uncaught[i + 1:]:
                fp_b = Path(b.get("file_path", ""))
                if not fp_b.exists():
                    continue
                try:
                    sb = fp_b.stat().st_size
                except OSError:
                    continue
                if sa == sb:
                    sim = self.name_similarity(fp_a.stem, fp_b.stem)
                    if sim >= DUPLICATE_NAME_SIMILARITY_THRESHOLD:
                        groups.append({
                            "primary": str(fp_a),
                            "duplicates": [str(fp_b)],
                            "rule": f"size_name_similarity(sim={sim:.2f})",
                            "confidence": sim,
                        })

        # Rule 3 — metadata similarity
        for i, a in enumerate(uncaught):
            ft = a.get("file_type", a.get("media_type", ""))
            for b in uncaught[i + 1:]:
                if _metadata_similar(a, b, ft):
                    groups.append({
                        "primary": a.get("file_path"),
                        "duplicates": [b.get("file_path")],
                        "rule": "metadata_similarity",
                        "confidence": 0.8,
                    })

        # Rule 4 — extension-independent match (v1.0 placeholder — log only)
        for h, recs in hash_groups.items():
            exts = {Path(r.get("file_path", "")).suffix for r in recs}
            if len(exts) > 1 and len(recs) >= 2:
                self._logger.log_action(
                    "duplicate_resolver", "potential_duplicate",
                    recs[0].get("file_path", "?"),
                    f"cross-format: {exts}"
                )

        return groups

    def select_primary(self, file_group: list[dict]) -> dict:
        """
        Priority per spec E-2:
          1. Richest metadata (most non-empty keys)
          2. Newest mod date
          3. Largest file size
          4. Alphabetically first
        """
        def richness(rec: dict) -> int:
            return sum(1 for v in rec.values() if v)

        def score(rec: dict) -> tuple:
            fp = Path(rec.get("file_path", ""))
            try:
                st = fp.stat()
                return (richness(rec), st.st_mtime, st.st_size, fp.name)
            except OSError:
                return (richness(rec), 0, 0, fp.name)

        return sorted(file_group, key=score, reverse=True)[0]

    def quarantine(self, duplicate: Path, reason: str) -> Path:
        """
        Move *duplicate* to the quarantine directory.
        Returns the new Path inside quarantine.
        Preserves name or appends _v2, _v3 etc on conflict.
        Raises QuarantineError on failure.
        """
        dest_dir = self._config.duplicate_quarantine
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / duplicate.name
        n = 2
        while dest.exists():
            dest = dest_dir / f"{duplicate.stem}_v{n}{duplicate.suffix}"
            n += 1

        try:
            shutil.move(str(duplicate), str(dest))
        except OSError as exc:
            raise QuarantineError(str(duplicate), str(dest), str(exc)) from exc

        self._logger.log_action(
            "duplicate_resolver", "quarantined", str(duplicate),
            f"reason={reason} dest={dest}"
        )
        return dest

    def resolve(self, metadata_records: list[dict]) -> dict:
        """
        Full pipeline: compute hashes → detect → select primary → quarantine.
        Returns summary dict per spec E-2.
        """
        groups = self.detect_duplicates(metadata_records)
        files_quarantined = 0
        details: list[dict] = []

        for group in groups:
            # select_primary expects list[dict] of metadata records
            primary_path = group["primary"]
            for dup_path in group["duplicates"]:
                try:
                    q_path = self.quarantine(Path(dup_path), group["rule"])
                    files_quarantined += 1
                    details.append({
                        "primary": primary_path,
                        "quarantined": str(q_path),
                        "rule": group["rule"],
                    })
                except (QuarantineError, OSError) as exc:
                    self._logger.log_error("duplicate_resolver", str(exc))

        return {
            "groups_found": len(groups),
            "files_quarantined": files_quarantined,
            "details": details,
        }


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _sha256(path: Path) -> str:
    """Return hex SHA-256 digest.  Reads in 64 KiB chunks."""
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _metadata_similar(a: dict, b: dict, file_type: str) -> bool:
    """
    Rule 3 — type-specific metadata similarity check.
    Per spec E-2.
    """
    if file_type == "audio":
        return (
            a.get("instrument") == b.get("instrument") and
            a.get("bpm") == b.get("bpm") and
            a.get("key") == b.get("key") and
            a.get("duration_seconds") == b.get("duration_seconds") and
            all(a.get(k) for k in ("instrument", "bpm"))
        )
    elif file_type == "image":
        return (
            a.get("resolution") == b.get("resolution") and
            a.get("subjects") == b.get("subjects") and
            a.get("embedding_reference") == b.get("embedding_reference") and
            any(a.get(k) for k in ("resolution", "subjects"))
        )
    elif file_type == "document":
        return (
            a.get("title") == b.get("title") and
            a.get("summary") == b.get("summary") and
            a.get("keywords") == b.get("keywords") and
            a.get("title")  # must have at least title
        )
    elif file_type == "video":
        return (
            a.get("duration_seconds") == b.get("duration_seconds") and
            a.get("resolution") == b.get("resolution") and
            any(a.get(k) for k in ("duration_seconds", "resolution"))
        )
    return False
