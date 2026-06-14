"""Tests for BSFCConfig and constants (C-2)."""

from pathlib import Path
import pytest
from bsfc.config import BSFCConfig, FILE_TYPES, JUNK_EXTENSIONS


def test_file_types_structure():
    assert "image" in FILE_TYPES
    assert "audio" in FILE_TYPES
    assert "video" in FILE_TYPES
    assert "document" in FILE_TYPES
    assert isinstance(FILE_TYPES["image"], (list, tuple, set))


def test_junk_extensions_are_strings():
    for ext in JUNK_EXTENSIONS:
        assert isinstance(ext, str)


def test_config_paths_derived_from_root(tmp_path):
    cfg = BSFCConfig(tmp_path)
    assert cfg.project_root == tmp_path
    # Paths follow the numbered spec layout (0_system .. 8_logs).
    assert cfg.intake_dir == tmp_path / "1_intake"
    assert cfg.library_dir == tmp_path / "6_library_scope"
    assert cfg.quarantine_dir == tmp_path / "5_junk_filter" / "quarantine"


def test_ensure_directories_creates_dirs(tmp_path):
    cfg = BSFCConfig(tmp_path)
    cfg.ensure_directories()
    assert cfg.intake_dir.exists()
    assert cfg.library_dir.exists()
    assert cfg.quarantine_dir.exists()


def test_validate_returns_list(tmp_path):
    cfg = BSFCConfig(tmp_path)
    result = cfg.validate()
    assert isinstance(result, list)


def test_comfyui_defaults(tmp_path):
    cfg = BSFCConfig(tmp_path)
    assert cfg.comfyui_host == "127.0.0.1"
    assert isinstance(cfg.comfyui_port, int)
