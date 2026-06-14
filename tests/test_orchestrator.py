"""Tests for Orchestrator (H-1)."""

from pathlib import Path
import pytest
from bsfc.orchestrator import Orchestrator, RunResult


def test_run_empty_dir(config, logger):
    # Intake dir is empty — should produce zeros, not crash
    orch = Orchestrator(config, logger)
    orch.build_pipeline()
    result = orch.run(config.intake_dir)
    assert isinstance(result, RunResult)
    assert result.processed == 0
    assert result.errors == 0


def test_run_single_text_file(config, logger, tmp_path):
    src = config.intake_dir
    src.mkdir(parents=True, exist_ok=True)
    f = src / "hello.txt"
    f.write_text("Hello from orchestrator test!\n" * 10, encoding="utf-8")

    orch = Orchestrator(config, logger)
    orch.build_pipeline()
    result = orch.run(src)
    # processed/duplicate/junk/error — any outcome is acceptable; no crash is the key assertion
    assert result.processed + result.errors + result.duplicates + result.junk >= 1


def test_run_result_to_dict():
    r = RunResult(processed=3, duplicates=0, junk=0, errors=0)
    d = r.to_dict()
    assert d["processed"] == 3
    assert d["errors"] == 0
    assert "summary" in d
