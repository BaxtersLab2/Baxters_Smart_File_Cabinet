"""Tests for TimelineEngine (F-1) and SearchEngine (F-2)."""

import json
from datetime import datetime
from pathlib import Path

from bsfc.timeline_engine import TimelineEngine
from bsfc.search_engine import SearchEngine


# ---------------------------------------------------------------------------
# Timeline — buckets are YYYY/MM/DD/HH based on import time (spec F-1)
# ---------------------------------------------------------------------------

def test_compute_bucket_is_import_time(config, logger, tmp_path):
    engine = TimelineEngine(config, logger)
    f = tmp_path / "f.txt"
    f.write_text("x", encoding="utf-8")
    assert engine.compute_bucket(f) == datetime.now().strftime("%Y/%m/%d/%H")


def test_add_and_query_bucket(config, logger, tmp_path):
    engine = TimelineEngine(config, logger)
    f = tmp_path / "doc.txt"
    f.write_text("hello", encoding="utf-8")
    entry = engine.create_timeline_entry(
        f, {"title": "My Doc", "tags": ["alpha", "beta"]}, "document"
    )
    engine.add_to_index(entry)

    # Query by the YYYY/MM prefix (partial-match supported by query_bucket).
    prefix = datetime.now().strftime("%Y/%m")
    results = engine.query_bucket(prefix)
    assert len(results) >= 1
    assert results[0]["file_name"] == "doc.txt"


def test_all_buckets(config, logger, tmp_path):
    engine = TimelineEngine(config, logger)
    f = tmp_path / "a.txt"
    f.write_text("a", encoding="utf-8")
    engine.add_to_index(engine.create_timeline_entry(f, {}, "document"))
    buckets = engine.all_buckets()
    assert datetime.now().strftime("%Y/%m/%d/%H") in buckets


# ---------------------------------------------------------------------------
# Search — tag matching over JSON metadata in loader output dirs (spec F-2)
# ---------------------------------------------------------------------------

def _write_metadata(config, file_path, tags, media_type="document"):
    """Drop a metadata JSON file where SearchEngine.load_index() looks for it."""
    out_dir = config.loader_output_document
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = Path(file_path).stem
    (out_dir / f"{stem}.json").write_text(
        json.dumps({
            "file_path": file_path,
            "media_type": media_type,
            "file_type": media_type,
            "tags": tags,
        }),
        encoding="utf-8",
    )


def test_search_finds_by_tag(config, logger):
    _write_metadata(config, "/a.txt", ["sunset", "beach"])
    _write_metadata(config, "/b.txt", ["ocean", "waves"])

    engine = SearchEngine(config, logger)
    engine.load_index()
    out = engine.search("sunset")
    assert out["search_mode"] == "tags"
    assert len(out["results"]) == 1
    assert out["results"][0]["file"] == "/a.txt"


def test_search_by_type(config, logger):
    _write_metadata(config, "/c.txt", ["report"], media_type="document")

    engine = SearchEngine(config, logger)
    engine.load_index()
    out = engine.search_by_type("report", "document")
    assert len(out["results"]) == 1
    assert out["results"][0]["file"] == "/c.txt"


def test_search_empty_query(config, logger):
    engine = SearchEngine(config, logger)
    engine.load_index()
    out = engine.search("")
    assert isinstance(out, dict)
    assert out["results"] == []
