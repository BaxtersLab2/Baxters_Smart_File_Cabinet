"""
End-to-end integration test for the BSFC pipeline.

Sets up a temporary project root, drops real test files into the intake
directory, runs the full Orchestrator pipeline, and asserts that each
stage produced the expected side-effects.

Run with:
    python3 tests/test_integration.py
or:
    pytest tests/test_integration.py -v
"""

from __future__ import annotations

import os
import sys
import tempfile
import textwrap
from pathlib import Path

# ── importable without installing ──────────────────────────────────────────
SRC = Path(__file__).resolve().parent.parent / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from bsfc.config import BSFCConfig
from bsfc.logger import BSFCLogger
from bsfc.orchestrator import Orchestrator
from bsfc.state import SystemState

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_project(tmp: Path) -> BSFCConfig:
    """Create a fully-populated BSFCConfig pointing at *tmp*."""
    cfg = BSFCConfig(tmp)
    cfg.ensure_directories()
    return cfg


def _populate_intake(intake: Path) -> dict[str, Path]:
    """
    Write a small set of real-content test files into *intake*.
    Returns a dict mapping label → Path.
    """
    files: dict[str, Path] = {}

    # Plain text document
    doc = intake / "readme.txt"
    doc.write_text("Hello from BSFC integration test.\nLine two.\n", encoding="utf-8")
    files["document"] = doc

    # Python source file (code type)
    py = intake / "hello.py"
    py.write_text('print("hello world")\n', encoding="utf-8")
    files["code"] = py

    # Minimal valid PNG (1×1 white pixel)
    png = intake / "test_image.png"
    png.write_bytes(
        bytes([
            0x89,0x50,0x4E,0x47,0x0D,0x0A,0x1A,0x0A,   # PNG signature
            0x00,0x00,0x00,0x0D, 0x49,0x48,0x44,0x52,   # IHDR chunk length+type
            0x00,0x00,0x00,0x01, 0x00,0x00,0x00,0x01,   # width=1, height=1
            0x08,0x02, 0x00,0x00,0x00,                   # bit depth, color type, compression…
            0x90,0x77,0x53,0xDE,                          # IHDR CRC
            0x00,0x00,0x00,0x0C, 0x49,0x44,0x41,0x54,   # IDAT chunk
            0x08,0xD7,0x63,0xF8,0xFF,0xFF,0x3F,0x00,
            0x05,0xFE,0x02,0xFE,                          # compressed pixel data
            0xA4,0x81,0x99,0x31,                          # IDAT CRC
            0x00,0x00,0x00,0x00, 0x49,0x45,0x4E,0x44,   # IEND
            0xAE,0x42,0x60,0x82,                          # IEND CRC
        ])
    )
    files["image"] = png

    # Zero-byte file (should be classified as junk)
    zero = intake / "empty.tmp"
    zero.write_bytes(b"")
    files["junk_zero"] = zero

    # Known-junk extension
    tmp_file = intake / "cache.tmp"
    tmp_file.write_text("stale cache", encoding="utf-8")
    files["junk_ext"] = tmp_file

    # Duplicate of the document (same content, different name)
    dup = intake / "readme_copy.txt"
    dup.write_text("Hello from BSFC integration test.\nLine two.\n", encoding="utf-8")
    files["duplicate"] = dup

    return files


# ---------------------------------------------------------------------------
# Assertions
# ---------------------------------------------------------------------------

def _assert_result(result, files: dict[str, Path]) -> list[str]:
    """Return list of failure messages (empty = all pass)."""
    failures: list[str] = []

    # At least one file was processed end-to-end.
    if result.processed < 1:
        failures.append(f"Expected processed >= 1, got {result.processed}")

    # The duplicate copy of readme.txt should be detected.
    if result.duplicates < 1:
        failures.append(f"Expected duplicates >= 1, got {result.duplicates}")

    # The zero-byte and .tmp files should be quarantined as junk (these route
    # through the junk filter even though they have no dedicated loader).
    if result.junk < 1:
        failures.append(f"Expected junk >= 1, got {result.junk}")

    # Errors should be minimal — the synthetic test PNG may cause a loader error;
    # tolerate up to 1.
    if result.errors > 1:
        failures.append(f"Expected <= 1 errors, got {result.errors}")

    return failures


def _assert_metadata_csv(cfg: BSFCConfig) -> list[str]:
    """CSV index should exist and have at least one data row."""
    failures: list[str] = []
    csv = cfg.spreadsheet_index
    if not csv.exists():
        failures.append(f"Metadata CSV not created: {csv}")
        return failures
    lines = csv.read_text(encoding="utf-8").splitlines()
    if len(lines) < 2:
        failures.append(f"Metadata CSV has no data rows: {csv}")
    return failures


def _assert_logs(cfg: BSFCConfig) -> list[str]:
    """Actions log should exist and be non-empty."""
    failures: list[str] = []
    log = cfg.actions_log
    if not log.exists():
        failures.append(f"Actions log not created: {log}")
    elif log.stat().st_size == 0:
        failures.append(f"Actions log is empty: {log}")
    return failures


def _assert_library_entries(cfg: BSFCConfig) -> list[str]:
    """Library dir should contain at least one entry (symlink, hardlink, or copy)."""
    failures: list[str] = []
    lib = cfg.library_dir
    if not lib.exists():
        failures.append(f"Library dir does not exist: {lib}")
        return failures
    entries = [p for p in lib.rglob("*") if p.is_file() or p.is_symlink()]
    if not entries:
        failures.append(f"No entries created in library dir: {lib}")
    return failures


def _assert_timeline(cfg: BSFCConfig) -> list[str]:
    """Timeline JSON index should exist and contain at least one entry."""
    failures: list[str] = []
    index_file = cfg.timeline_dir / "timeline_index.json"
    if not index_file.exists():
        failures.append(f"Timeline index not created: {index_file}")
        return failures
    import json
    try:
        entries = json.loads(index_file.read_text(encoding="utf-8"))
    except Exception as exc:
        failures.append(f"Timeline index unreadable: {exc}")
        return failures
    if not entries:
        failures.append(f"Timeline index is empty: {index_file}")
    return failures


# ---------------------------------------------------------------------------
# Main test runner
# ---------------------------------------------------------------------------

def run_integration_test(verbose: bool = True) -> bool:
    """
    Returns True if all assertions pass, False otherwise.
    Prints a structured report when verbose=True.
    """
    sep = "=" * 60

    with tempfile.TemporaryDirectory(prefix="bsfc_integration_") as tmp_str:
        tmp = Path(tmp_str)

        if verbose:
            print(f"\n{sep}")
            print(f"  BSFC END-TO-END INTEGRATION TEST")
            print(f"{sep}")
            print(f"  Temp workspace: {tmp}")

        # ── Setup ──────────────────────────────────────────────────────────
        cfg = _make_project(tmp)
        files = _populate_intake(cfg.intake_dir)

        if verbose:
            print(f"\n[INTAKE] Seeded {len(files)} test files:")
            for label, p in files.items():
                size = p.stat().st_size if p.exists() else 0
                print(f"    {label:<16} {p.name}  ({size} bytes)")

        # ── Run pipeline ───────────────────────────────────────────────────
        logger = BSFCLogger(cfg)
        state = SystemState.load(cfg)
        orch = Orchestrator(cfg, logger, state, comfyui_client=None)
        orch.build_pipeline()

        if verbose:
            print("\n[PIPELINE] Running full pipeline (--no-comfyui)...")
        result = orch.run()

        if verbose:
            print(f"[PIPELINE] Done — {result.summary}")
            print(f"  processed={result.processed}  duplicates={result.duplicates}"
                  f"  junk={result.junk}  errors={result.errors}")

        # ── Assertions ────────────────────────────────────────────────────
        all_failures: list[str] = []

        checks = [
            ("RunResult",          _assert_result(result, files)),
            ("Metadata CSV",       _assert_metadata_csv(cfg)),
            ("Actions Log",        _assert_logs(cfg)),
            ("Library Entries",    _assert_library_entries(cfg)),
            ("Timeline Buckets",   _assert_timeline(cfg)),
        ]

        if verbose:
            print(f"\n{sep}")
            print("  ASSERTION RESULTS")
            print(sep)

        for name, failures in checks:
            status = "PASS" if not failures else "FAIL"
            if verbose:
                print(f"  [{status:4}]  {name}")
            if failures:
                for msg in failures:
                    if verbose:
                        print(f"           ! {msg}")
                all_failures.extend(failures)

        if verbose:
            print(sep)
            if all_failures:
                print(f"  RESULT: FAILED ({len(all_failures)} assertion(s))\n")
            else:
                print("  RESULT: ALL CHECKS PASSED\n")

        return len(all_failures) == 0


# ── pytest entry-points ────────────────────────────────────────────────────

def test_full_pipeline_produces_output():
    """pytest-discoverable wrapper."""
    assert run_integration_test(verbose=True), "Integration test failed"


# ── standalone runner ──────────────────────────────────────────────────────

if __name__ == "__main__":
    ok = run_integration_test(verbose=True)
    sys.exit(0 if ok else 1)
