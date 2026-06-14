"""Tests for JunkFilter (E-3)."""

from bsfc.junk_filter import JunkFilter


def test_junk_by_extension(config, logger, tmp_path):
    f = tmp_path / "file.tmp"
    f.write_text("x", encoding="utf-8")
    jf = JunkFilter(config, logger)
    is_junk, rule = jf.is_junk(f)
    assert is_junk
    assert rule == "temporary"


def test_junk_zero_byte(config, logger, tmp_path):
    f = tmp_path / "empty.txt"
    f.write_bytes(b"")
    jf = JunkFilter(config, logger)
    is_junk, rule = jf.is_junk(f)
    assert is_junk
    assert rule == "zero_byte"


def test_junk_broken_download(config, logger, tmp_path):
    f = tmp_path / "movie.crdownload"
    f.write_text("partial", encoding="utf-8")
    jf = JunkFilter(config, logger)
    is_junk, rule = jf.is_junk(f)
    assert is_junk
    assert rule == "broken_download"


def test_clean_file(config, logger, tmp_path):
    f = tmp_path / "document.txt"
    f.write_text("Hello world!", encoding="utf-8")
    jf = JunkFilter(config, logger)
    is_junk, rule = jf.is_junk(f)
    assert not is_junk


def test_quarantine_junk(config, logger, tmp_path):
    f = tmp_path / "file.tmp"
    f.write_text("junk", encoding="utf-8")
    jf = JunkFilter(config, logger)
    is_junk, rule = jf.is_junk(f)
    dest = jf.quarantine(f, rule)
    assert dest is not None
    assert dest.exists()
    assert not f.exists()


def test_manifest_updated(config, logger, tmp_path):
    f = tmp_path / "bad.tmp"
    f.write_text("bad", encoding="utf-8")
    jf = JunkFilter(config, logger)
    is_junk, rule = jf.is_junk(f)
    jf.quarantine(f, rule)

    manifest = config.junk_quarantine / "manifest.txt"
    assert manifest.exists()
    lines = [ln for ln in manifest.read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert len(lines) >= 1
    # Manifest format: "[ts] [src] [rule] [dest]"
    assert "temporary" in lines[0]
