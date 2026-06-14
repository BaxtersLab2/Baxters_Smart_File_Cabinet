"""Tests for MetadataNormalizer (E-1)."""

import pytest
from bsfc.metadata_normalizer import MetadataNormalizer, _to_int, _to_float
from bsfc.errors import MetadataError


def _base_meta(**kwargs):
    base = {
        "title": "Test File",
        "file_path": "/some/file.txt",
        "media_type": "document",
        "tags": ["hello", "world"],
        "file_size": 1024,
    }
    base.update(kwargs)
    return base


def test_normalize_title_coercion(config, logger):
    norm = MetadataNormalizer(config, logger)
    meta = _base_meta(title=None)
    result = norm.normalize(meta)
    assert result["title"] == "untitled"


def test_normalize_tags_string_to_list(config, logger):
    norm = MetadataNormalizer(config, logger)
    meta = _base_meta(tags="alpha,beta,gamma")
    result = norm.normalize(meta)
    assert isinstance(result["tags"], list)
    assert len(result["tags"]) == 3


def test_normalize_file_size_int(config, logger):
    norm = MetadataNormalizer(config, logger)
    meta = _base_meta(file_size="4096")
    result = norm.normalize(meta)
    assert result["file_size"] == 4096


def test_normalize_unknown_media_type(config, logger):
    norm = MetadataNormalizer(config, logger)
    meta = _base_meta(media_type="banana")
    result = norm.normalize(meta)
    assert result["media_type"] == "other"


def test_validate_ok(config, logger):
    norm = MetadataNormalizer(config, logger)
    meta = norm.normalize(_base_meta())
    norm.validate(meta)  # should not raise


def test_index_and_load_roundtrip(config, logger):
    norm = MetadataNormalizer(config, logger)
    meta = norm.normalize(_base_meta(), "document")
    norm.index(meta)
    rows = norm.load_index()
    assert len(rows) == 1
    # "title" is not part of the CSV schema (CSV_COLUMNS); verify columns that are.
    assert rows[0]["file_type"] == "document"
    assert rows[0]["tags"] == ["hello", "world"]


def test_to_int_coercion():
    assert _to_int("3.7") == 3
    assert _to_int(None) == 0
    assert _to_int("abc") == 0


def test_to_float_coercion():
    assert _to_float("3.14") == pytest.approx(3.14)
    assert _to_float(None) == 0.0
