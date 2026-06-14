"""Shared pytest fixtures for BSFC tests."""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

import pytest

from bsfc.config import BSFCConfig
from bsfc.logger import BSFCLogger


@pytest.fixture
def tmp_project(tmp_path: Path) -> Path:
    """Return a temporary project root with all required subdirectories created."""
    config = BSFCConfig(tmp_path)
    config.ensure_directories()
    return tmp_path


@pytest.fixture
def config(tmp_project: Path) -> BSFCConfig:
    return BSFCConfig(tmp_project)


@pytest.fixture
def logger(config: BSFCConfig) -> BSFCLogger:
    return BSFCLogger(config)


@pytest.fixture
def sample_text_file(tmp_path: Path) -> Path:
    """A small plain-text file."""
    p = tmp_path / "sample.txt"
    p.write_text("Hello world. This is a test document.\n" * 20, encoding="utf-8")
    return p


@pytest.fixture
def sample_small_image(tmp_path: Path) -> Path:
    """A 1×1 white PNG created with Pillow (skipped if Pillow absent)."""
    try:
        from PIL import Image
        img_path = tmp_path / "test_image.png"
        img = Image.new("RGB", (1, 1), color=(255, 255, 255))
        img.save(img_path)
        return img_path
    except ImportError:
        pytest.skip("Pillow not installed")
