"""Tests for document loader (D-6) and image loader (D-3)."""

from pathlib import Path
import pytest
from bsfc.loaders.document_loader import DocumentLoader, _extract_keywords


def test_document_loader_plaintext(config, logger, sample_text_file):
    loader = DocumentLoader(config, logger)
    metadata = loader.process(sample_text_file)
    assert metadata["media_type"] == "document"
    assert metadata["word_count"] > 0
    assert isinstance(metadata["tags"], list)


def test_document_loader_missing_file(config, logger, tmp_path):
    loader = DocumentLoader(config, logger)
    from bsfc.errors import LoaderError
    with pytest.raises(LoaderError):
        loader.process(tmp_path / "ghost.txt")


def test_extract_keywords_basic():
    text = "python python python programming language code project"
    keywords = _extract_keywords(text)
    assert "python" in keywords
    assert isinstance(keywords, list)


def test_extract_keywords_empty():
    assert _extract_keywords("") == []


def test_image_loader_basic(config, logger, sample_small_image):
    from bsfc.loaders.image_loader import ImageLoader
    loader = ImageLoader(config, logger)
    metadata = loader.process(sample_small_image)
    assert metadata["media_type"] == "image"
    assert metadata["width"] == 1
    assert metadata["height"] == 1
