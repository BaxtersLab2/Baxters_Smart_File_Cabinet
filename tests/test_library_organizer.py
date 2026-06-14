"""Tests for LibraryOrganizer (E-4)."""

from pathlib import Path
from bsfc.library_organizer import LibraryOrganizer, sanitize_dirname


def _meta(tmp_path: Path, **kwargs) -> dict:
    f = tmp_path / "source.txt"
    f.write_text("content", encoding="utf-8")
    base = {
        "title": "My File",
        "file_path": str(f),
        "media_type": "document",
        "date_indexed": "2024-03-15 10:00:00",
        "topic": "notes",
    }
    base.update(kwargs)
    return base


def test_compute_library_path_structure(config, logger, tmp_path):
    organizer = LibraryOrganizer(config, logger)
    meta = _meta(tmp_path, topic="reports")
    src = Path(meta["file_path"])
    dest = organizer.compute_library_path(src, meta, "document")
    parts = dest.parts
    # Documents are filed under library/documents/<topic>/<filename>
    assert "documents" in parts
    assert "reports" in parts
    assert dest.name == src.name


def test_sanitize_dirname_removes_special_chars():
    # Disallowed characters are stripped; spaces become underscores; lowercased.
    assert sanitize_dirname("hello/world") == "helloworld"
    assert sanitize_dirname("file:name") == "filename"
    assert sanitize_dirname("Hello World") == "hello_world"
    assert sanitize_dirname("***") == "untitled"


def test_plan_returns_dict(config, logger, tmp_path):
    organizer = LibraryOrganizer(config, logger)
    meta = _meta(tmp_path)
    src = Path(meta["file_path"])
    plan = organizer.plan(src, meta, "document")
    assert "source" in plan
    assert "destination" in plan


def test_place_creates_entry(config, logger, tmp_path):
    organizer = LibraryOrganizer(config, logger)
    src = tmp_path / "to_link.txt"
    src.write_text("link me", encoding="utf-8")
    meta = {
        "title": "To Link",
        "file_path": str(src),
        "media_type": "document",
        "date_indexed": "2024-01-10",
        "topic": "misc",
    }
    # place() prefers a symlink but falls back to hardlink/copy where symlinks
    # aren't permitted (e.g. Windows), so it builds a library entry everywhere.
    dest = organizer.place(src, meta, "document")
    assert dest.exists()
    # The library is a *view* — the original file always stays in place.
    assert src.exists()
    assert dest.read_text(encoding="utf-8") == "link me"
