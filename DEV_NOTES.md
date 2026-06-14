# BSFC Development Notes

## Project Overview
**Baxters Smart File Cabinet** — Deterministic local file management system with automatic classification, deduplication, and semantic organization.

**Version**: 1.0.0  
**Status**: Test-verified, ready for integration testing  
**Location**: `/home/baxter/Desktop/workspace/baxters smart file cabinet winlin multi/`

---

## Development Timeline

### 2026-01-26: Initial Structure
- All subsystem blocks defined
- Folder architecture established
- Schema definitions prepared
- Status: "SYSTEM READY FOR ACTIVATION" (structural validation)

### 2026-04-26: Test Stabilization Pass ✅
**Session Focus**: Aligned test suite with current source APIs

**Completed**:
- Fixed API drift across 8 test files
- Updated method signatures (JunkFilter, LibraryOrganizer, TimelineEngine)
- Corrected data model expectations (RunResult fields)
- Verified all source compiles cleanly

**Results**:
- ✅ 32/32 tests passing
- ✅ All source syntax-clean
- ✅ Ready for integration testing

**Detailed handoff**: See [HANDOFF_2026-04-26.md](HANDOFF_2026-04-26.md)

### 2026-06-13: Windows Re-stabilization + Bug Fixes ✅
**Session Focus**: Realign the test suite on the Windows ("winlin multi") checkout and fix real bugs

**Context**: On arrival this checkout had **24/57 tests failing** (2 import errors + 22 failures) despite the 2026-04-26 handoff claiming 32/32 — fork drift between the multi-platform copies; the prior fix never reached this tree.

**Completed**:
- Realigned all drifted tests to the actual source API (tests → source)
- Replaced `tests/run_tests.py` (a 459-line duplicate suite, the root cause of the false "passing" claim) with a thin pytest launcher
- **Fix**: cross-platform `LibraryOrganizer.place()` — symlink → hardlink → copy fallback (Windows had no symlink privilege; `6_library_scope` was never built)
- **Fix**: orchestrator junk routing — `other`/`*.tmp`/zero-byte files now quarantined as junk instead of counted as errors
- **Fix**: `broken_download` junk rule made reachable (split out `BROKEN_DOWNLOAD_EXTENSIONS`)
- **Fix**: daemon scheduling wired up — `ScheduleRules.permits_now()`/`mark_fired()` (daily/weekly/interval), `main_loop` now honors `schedule_rules.txt`; removed dead `SystemState.schedule_permits_now()`
- Added `pytest` to `requirements.txt`

**Results**:
- ✅ 74 passed, 0 skipped (`pytest`)
- ✅ Integration: `Processed 3, Duplicates 1, Junk 2, Errors 0` — ALL CHECKS PASSED
- ✅ All 38 modules import cleanly

**Detailed handoff**: See [HANDOFF_2026-06-13.md](HANDOFF_2026-06-13.md)

**Next Priority**: Rebuild `.deb` (the `deb_build/` copy is stale); manual GUI smoke test

---

## Current Architecture

### Core Pipeline
```
INTAKE → LOAD → NORMALIZE → DEDUPLICATE → JUNK FILTER → 
ORGANIZE → TIMELINE → SEARCH INDEX → LOG
```

### Key Modules (27 total)
- **orchestrator.py** — Pipeline coordinator
- **intake.py** — File classification (7 types)
- **loaders/** — Media metadata extraction (audio, image, video, document)
- **metadata_normalizer.py** — CSV indexing (13 fields)
- **duplicate_resolver.py** — 4-rule deduplication
- **junk_filter.py** — 7-rule junk classification
- **library_organizer.py** — Symlink-based semantic organization
- **timeline_engine.py** — YYYY/MM/DD/HH temporal indexing
- **search_engine.py** — Tag-based search (v1.0: tier 1 only)
- **main.py** — CLI with daemon loop
- **gui/** — PyQt6 control panel (5 sections)
- **comfyui_client.py** — Optional AI enhancement integration

### Test Coverage
- **74 tests** covering all major subsystems (pytest)
- Launcher: `tests/run_tests.py` (delegates to pytest; stdlib fallback)
- Pytest suite: `tests/test_*.py` (`pytest` is in `requirements.txt`)

### Packaging
- **Format**: Debian .deb
- **Artifact**: `bsfc_1.0.0_all.deb`
- **Build**: `make deb`
- **Dependencies**: python3-pillow, python3-pyqt6, python3-requests

---

## Quick Reference

### Run Tests
```bash
python3 tests/run_tests.py
```

### Check Syntax
```bash
make lint
# or
python3 -m py_compile src/bsfc/*.py src/bsfc/loaders/*.py src/bsfc/gui/*.py
```

### Build Package
```bash
make deb
```

### Install & Test
```bash
sudo dpkg -i bsfc_1.0.0_all.deb
bsfc --version
bsfc --help
```

### Run Once (Test Mode)
```bash
bsfc --once --source /path/to/test/files
```

---

## Known Issues / Notes

### Test Suite
- `pytest` is now a declared dependency (`requirements.txt`); run via `python -m pytest` or `tests/run_tests.py`
- GUI tests skipped (require display environment)

### Implementation Notes
- Library organizer creates a **view** of each file (source stays in place): symlink
  where permitted, else hardlink, else copy (Windows without symlink privilege)
- Timeline uses **current time** as primary timestamp (file ctime as fallback)
- Search engine loads JSON from loader output directories
- ComfyUI integration is **optional** (gracefully degrades if unavailable)

### API Conventions
- File paths passed as `Path` objects
- Metadata passed as `dict[str, Any]`
- File type passed as string: `"audio" | "image" | "video" | "document" | "code"`

---

## Documentation Structure

```
Baxters smart file cabinet instruction blocks/
├── 0_system/              # System state, readiness reports
├── 1_intake/              # File classification rules
├── 2_loaders/             # Metadata extraction specs
├── 2_renaming/            # Video processing pipeline (extensive)
├── 3_metadata/            # Schema definitions, CSV format
├── 4_duplicate_resolver/  # Deduplication strategies
├── 5_junk_filter/         # Junk classification rules
├── 6_library_scope/       # Organization templates
├── 7_timeline/            # Temporal indexing schema
├── 8_logs/                # Logging specifications
├── ui/                    # GUI specifications
├── BSFC instruction blocks/  # Module implementation specs (A-J)
├── final_instruction_manual.txt
└── subsystem_manifest.txt
```

---

## Next Session Checklist

### If continuing with integration testing:
- [ ] Install pytest: `pip3 install pytest pytest-qt pytest-cov`
- [ ] Run pytest suite: `make test`
- [ ] Install .deb: `sudo dpkg -i bsfc_1.0.0_all.deb`
- [ ] Verify install: `bsfc --version`
- [ ] Test CLI: `bsfc --once --source <test_dir>`
- [ ] Test GUI: Launch `bsfc` and verify panel renders

### If continuing with development:
- [ ] Review any new requirements
- [ ] Check for instruction block updates
- [ ] Verify specification compliance
- [ ] Update tests if APIs change

### If packaging for distribution:
- [ ] Test installation on clean system
- [ ] Verify all dependencies resolve
- [ ] Test uninstall/reinstall cycle
- [ ] Document any system-specific requirements

---

## Handoff History
- **2026-06-13**: [HANDOFF_2026-06-13.md](HANDOFF_2026-06-13.md) — Windows re-stabilization + 4 bug fixes (library/junk/broken-download/scheduling)
- **2026-04-26**: [HANDOFF_2026-04-26.md](HANDOFF_2026-04-26.md) — Test stabilization complete
