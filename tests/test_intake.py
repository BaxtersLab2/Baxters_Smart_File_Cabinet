"""Tests for IntakeBlaster (D-1)."""

from pathlib import Path
import pytest
from bsfc.intake import IntakeBlaster
from bsfc.errors import IntakeError


def test_classify_image(config, logger, tmp_path):
    img = tmp_path / "photo.jpg"
    img.write_bytes(b"\xff\xd8\xff")  # JPEG magic bytes
    blaster = IntakeBlaster(config, logger)
    assert blaster.classify(img) == "image"


def test_classify_audio(config, logger, tmp_path):
    f = tmp_path / "track.mp3"
    f.write_bytes(b"\xff\xfb\x90\x00")
    blaster = IntakeBlaster(config, logger)
    assert blaster.classify(f) == "audio"


def test_classify_other(config, logger, tmp_path):
    f = tmp_path / "mystery.xyz"
    f.write_text("data", encoding="utf-8")
    blaster = IntakeBlaster(config, logger)
    assert blaster.classify(f) == "other"


def test_classify_missing_file(config, logger, tmp_path):
    blaster = IntakeBlaster(config, logger)
    with pytest.raises(IntakeError):
        blaster.classify(tmp_path / "nonexistent.jpg")


def test_classify_batch(config, logger, tmp_path):
    img = tmp_path / "a.png"
    txt = tmp_path / "b.txt"
    img.write_bytes(b"\x89PNG\r\n\x1a\n")
    txt.write_text("hello", encoding="utf-8")
    blaster = IntakeBlaster(config, logger)
    result = blaster.classify_batch([img, txt])
    assert "image" in result
    assert "document" in result


def test_route_image(config, logger):
    blaster = IntakeBlaster(config, logger)
    assert blaster.route("image") == "image_loader"
    assert blaster.route("audio") == "audio_loader"
    assert blaster.route("other") == "junk_filter"


def test_scan_directory(config, logger, tmp_path):
    (tmp_path / "file1.txt").write_text("a", encoding="utf-8")
    (tmp_path / "file2.jpg").write_bytes(b"\xff\xd8")
    blaster = IntakeBlaster(config, logger)
    entries = blaster.scan(tmp_path)
    assert isinstance(entries, list)
    assert len(entries) == 2
