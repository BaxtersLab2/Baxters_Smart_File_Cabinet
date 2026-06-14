"""Document Loader — plain-text and PDF text extraction (D-6)."""

from __future__ import annotations

import datetime
import re
import subprocess
from pathlib import Path

from bsfc.config import BSFCConfig, TIMESTAMP_FORMAT
from bsfc.errors import LoaderError
from bsfc.logger import BSFCLogger
from bsfc.loaders.base_loader import BaseLoader

# Max bytes to read for auto-keyword extraction
_KEYWORD_SAMPLE_BYTES = 4096
_MIN_WORD_LEN = 4
_MAX_KEYWORDS = 10
_STOPWORDS = frozenset({
    "this", "that", "with", "from", "have", "been", "were",
    "they", "them", "their", "what", "when", "where", "which",
    "will", "would", "could", "should", "there", "then", "than",
    "also", "some", "into", "over", "more", "very", "just",
    "your", "after", "about", "these", "those",
})


class DocumentLoader(BaseLoader):
    """Extracts text content and derives keyword tags from documents."""

    loader_type = "document_loader"

    def extract_metadata(self, source_path: Path) -> dict:
        ext = source_path.suffix.lower().lstrip(".")
        if ext == "pdf":
            text, extraction_method = _extract_pdf(source_path, self.loader_type)
        else:
            text, extraction_method = _extract_plaintext(source_path, self.loader_type)

        keywords = _extract_keywords(text)
        word_count = len(text.split()) if text else 0
        stat = source_path.stat()

        return {
            "title": source_path.stem,
            "file_path": str(source_path),
            "media_type": "document",
            "file_format": ext,
            "extraction_method": extraction_method,
            "word_count": word_count,
            "text_sample": text[:500] if text else "",
            "tags": keywords,
            "file_size": stat.st_size,
            "date_indexed": datetime.datetime.now().strftime(TIMESTAMP_FORMAT),
        }


# ---------------------------------------------------------------------------
# Extraction helpers
# ---------------------------------------------------------------------------

def _extract_plaintext(path: Path, loader_type: str) -> tuple[str, str]:
    """Read plain-text file, handling common encodings. Returns (text, method)."""
    for encoding in ("utf-8", "utf-8-sig", "latin-1"):
        try:
            return path.read_text(encoding=encoding, errors="replace"), "plaintext"
        except OSError as exc:
            raise LoaderError(str(path), loader_type, str(exc)) from exc
    return "", "plaintext"


def _extract_pdf(path: Path, loader_type: str) -> tuple[str, str]:
    """
    Try pdftotext (poppler) first; fall back to a raw byte scan for ASCII.
    Returns (text, method_used).
    """
    # pdftotext pass
    try:
        result = subprocess.run(
            ["pdftotext", str(path), "-"],
            capture_output=True, text=True, timeout=60, check=False
        )
        if result.returncode == 0 and result.stdout.strip():
            return result.stdout, "pdftotext"
    except (FileNotFoundError, subprocess.TimeoutExpired):
        pass

    # Fallback — scan raw bytes for printable ASCII sequences
    try:
        raw = path.read_bytes()
        text = re.sub(rb"[^\x20-\x7E\n\r\t]", b" ", raw).decode("ascii", errors="replace")
        # Collapse whitespace runs
        text = re.sub(r"\s+", " ", text).strip()
        return text, "raw_ascii_fallback"
    except OSError as exc:
        raise LoaderError(str(path), loader_type, str(exc)) from exc


def _extract_keywords(text: str) -> list[str]:
    """Very simple frequency-based keyword extraction — no external NLP required."""
    if not text:
        return []
    words = re.findall(r"[a-zA-Z]{4,}", text[:_KEYWORD_SAMPLE_BYTES * 10])
    freq: dict[str, int] = {}
    for w in words:
        lw = w.lower()
        if lw not in _STOPWORDS:
            freq[lw] = freq.get(lw, 0) + 1
    sorted_words = sorted(freq, key=lambda k: freq[k], reverse=True)
    return sorted_words[:_MAX_KEYWORDS]
