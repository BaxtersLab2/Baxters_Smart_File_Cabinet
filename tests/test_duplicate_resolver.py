"""Tests for DuplicateResolver (E-2)."""

from pathlib import Path
import pytest
from bsfc.duplicate_resolver import DuplicateResolver, _sha256
from bsfc.errors import QuarantineError


def test_sha256_deterministic(tmp_path):
    f = tmp_path / "file.txt"
    f.write_text("hello", encoding="utf-8")
    assert _sha256(f) == _sha256(f)


def test_name_similarity_identical(config, logger):
    resolver = DuplicateResolver(config, logger)
    assert resolver.name_similarity("hello", "hello") == 1.0


def test_name_similarity_different(config, logger):
    resolver = DuplicateResolver(config, logger)
    assert resolver.name_similarity("abcde", "vwxyz") < 0.5


def test_no_duplicate_on_first_register(config, logger, tmp_path):
    resolver = DuplicateResolver(config, logger)
    f = tmp_path / "unique.txt"
    f.write_text("unique content", encoding="utf-8")
    resolver.register(f, {})
    group = resolver.check(f)
    assert group is None  # same file = no dup


def test_hash_duplicate_detected(config, logger, tmp_path):
    resolver = DuplicateResolver(config, logger)
    f1 = tmp_path / "a.txt"
    f2 = tmp_path / "b.txt"
    f1.write_text("same content", encoding="utf-8")
    f2.write_text("same content", encoding="utf-8")  # identical bytes

    resolver.register(f1, {})
    group = resolver.check(f2)
    assert group is not None
    assert group.reason == "hash_match"


def test_quarantine_moves_file(config, logger, tmp_path):
    resolver = DuplicateResolver(config, logger)
    dup = tmp_path / "dup.txt"
    dup.write_text("duplicate", encoding="utf-8")
    dest = resolver.quarantine(dup, "test")
    assert dest.exists()
    assert not dup.exists()
