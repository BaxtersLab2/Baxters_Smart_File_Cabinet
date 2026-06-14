"""Tests for BSFCLogger (C-3)."""

from pathlib import Path
import pytest
from bsfc.logger import BSFCLogger


def test_log_action_creates_log_file(config, logger):
    logger.log_action("test", "action", "/some/file.txt", "details=yes")
    log_path = config.action_log_path
    assert log_path.exists()
    content = log_path.read_text(encoding="utf-8")
    assert "action" in content
    assert "/some/file.txt" in content


def test_log_error(config, logger):
    logger.log_error("test_subsystem", "Something went wrong")
    log_path = config.error_log_path
    assert log_path.exists()
    assert "Something went wrong" in log_path.read_text(encoding="utf-8")


def test_log_info(config, logger):
    logger.log_info("info message here")
    # For now just ensure no exception is raised


def test_log_audit(config, logger):
    logger.log_audit("file_moved", {"from": "/a", "to": "/b"})
