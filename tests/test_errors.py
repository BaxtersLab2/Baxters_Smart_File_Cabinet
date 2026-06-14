"""Tests for error classes (C-1)."""

import pytest
from bsfc.errors import (
    BSFCError, IntakeError, LoaderError, MetadataError,
    DuplicateError, QuarantineError, ComfyUIError, StateError,
)


def test_intake_error_fields():
    err = IntakeError("/path/file.txt", "not found")
    assert err.file_path == "/path/file.txt"
    assert err.reason == "not found"
    assert isinstance(err, BSFCError)


def test_loader_error_fields():
    err = LoaderError("/path/file.mp3", "audio_loader", "ffprobe missing")
    assert err.file_path == "/path/file.mp3"
    assert err.loader_type == "audio_loader"
    assert err.reason == "ffprobe missing"


def test_metadata_error():
    err = MetadataError("/x.txt", "missing field")
    assert isinstance(err, BSFCError)


def test_duplicate_error():
    err = DuplicateError("/dup.txt", "hash match")
    assert isinstance(err, BSFCError)


def test_quarantine_error():
    err = QuarantineError("/src.txt", "/quarantine/src.txt", "permission denied")
    assert isinstance(err, BSFCError)


def test_comfyui_error():
    err = ComfyUIError("http://localhost:8188", "timeout")
    assert isinstance(err, BSFCError)


def test_state_error():
    err = StateError("invalid state value")
    assert isinstance(err, BSFCError)


def test_all_errors_have_str():
    errors = [
        IntakeError("/f.txt", "r"),
        LoaderError("/f.txt", "lt", "r"),
        MetadataError("/f.txt", "r"),
        DuplicateError("/f.txt", "r"),
        QuarantineError("/s", "/d", "r"),
        ComfyUIError("url", "r"),
        StateError("r"),
    ]
    for e in errors:
        assert str(e)  # must have a non-empty string repr
