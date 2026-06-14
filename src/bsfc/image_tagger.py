"""Image tagger engine — reads source-URL metadata, detects payment receipts,
sorts images into subfolders and writes a searchable catalog CSV.

Metadata sources (in priority order):
  1. Windows Zone.Identifier NTFS alternate data stream  → exact download URL
  2. PIL EXIF text fields                                → software, description, keywords
  3. Filename keywords                                   → fallback signal

Payment folder registry covers the most common services.  Add more entries to
PAYMENT_REGISTRY as needed — it's just a list of (folder_name, [keywords]).
"""

from __future__ import annotations

import csv
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

IMAGE_EXTS: set[str] = {
    ".jpg", ".jpeg", ".png", ".gif", ".bmp",
    ".tiff", ".tif", ".webp", ".heic", ".heif",
}

#: (output_folder_name, [keyword_substrings_to_match_case_insensitively])
PAYMENT_REGISTRY: list[tuple[str, list[str]]] = [
    ("PayPal",      ["paypal"]),
    ("Venmo",       ["venmo"]),
    ("CashApp",     ["cashapp", "cash.app"]),
    ("Zelle",       ["zelle"]),
    ("Stripe",      ["stripe"]),
    ("Square",      ["square.com", "squareup"]),
    ("Apple_Pay",   ["apple.com/shop", "apple pay", "applepay"]),
    ("Google_Pay",  ["pay.google", "google pay", "googlepay"]),
    ("Amazon",      ["amazon.com", "amazon.co"]),
    ("eBay",        ["ebay.com", "ebay "]),
    ("Etsy",        ["etsy.com"]),
    ("Shopify",     ["shopify", "myshopify"]),
    ("Walmart",     ["walmart"]),
    ("Target",      ["target.com"]),
    ("Bank",        [
        "wellsfargo", "chase.com", "bankofamerica", "bofa",
        "citibank", "usbank", "tdbank", "truist", "suntrust",
        "regions.com", "ally.com", "pnc.com",
    ]),
    ("Receipt",     [
        "receipt", "invoice", "payment", "confirm", "transaction",
        "checkout", "order-confirm", "order_confirm", "purchase",
    ]),
]

# Keywords that indicate an image is probably a receipt even without a known URL
RECEIPT_FILENAME_KEYWORDS: set[str] = {
    "receipt", "invoice", "payment", "confirm", "transaction",
    "checkout", "order", "purchase", "statement",
}


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------

@dataclass
class ImageRecord:
    path: Path
    source_url: str = ""
    referring_url: str = ""
    source_domain: str = ""
    exif_text: str = ""
    tags: list[str] = field(default_factory=list)
    payment_type: str = ""
    dest_path: Path | None = None
    error: str = ""


@dataclass
class TagResult:
    scanned: int = 0
    tagged: int = 0
    payment_sorted: int = 0
    errors: int = 0
    records: list[ImageRecord] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Zone.Identifier reader (Windows NTFS alternate data stream)
# ---------------------------------------------------------------------------

def _read_zone(path: Path) -> dict[str, str]:
    """Read the Zone.Identifier ADS written by Windows when a file is downloaded.

    Returns a dict with lower-cased keys such as 'hosturl', 'referringurl'.
    Returns {} on any OS/permission error (non-Windows or ADS absent).
    """
    try:
        with open(str(path) + ":Zone.Identifier", "r",
                  encoding="utf-8", errors="ignore") as fh:
            content = fh.read()
        out: dict[str, str] = {}
        for line in content.splitlines():
            if "=" in line:
                k, _, v = line.partition("=")
                out[k.strip().lower()] = v.strip()
        return out
    except OSError:
        return {}


# ---------------------------------------------------------------------------
# EXIF text extractor
# ---------------------------------------------------------------------------

_EXIF_TEXT_TAGS = {
    "ImageDescription", "UserComment", "XPComment",
    "XPSubject", "XPKeywords", "XPTitle", "Artist",
    "Copyright", "Software",
}


def _read_exif_text(path: Path) -> str:
    """Return a space-joined string of all readable EXIF text fields."""
    try:
        from PIL import Image
        from PIL.ExifTags import TAGS

        img = Image.open(path)
        exif = img._getexif()  # type: ignore[attr-defined]
        if not exif:
            return ""

        parts: list[str] = []
        for tag_id, value in exif.items():
            tag = TAGS.get(tag_id, "")
            if tag not in _EXIF_TEXT_TAGS:
                continue
            if isinstance(value, bytes):
                # Windows XP tags are UTF-16-LE with null terminator
                try:
                    decoded = value.decode("utf-16-le", errors="ignore").rstrip("\x00")
                except Exception:
                    decoded = value.decode("utf-8", errors="ignore")
                parts.append(decoded)
            elif isinstance(value, str):
                parts.append(value)
        return " ".join(parts)
    except Exception:
        return ""


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _domain(url: str) -> str:
    """Extract bare hostname from a URL, stripping www. prefix."""
    if not url:
        return ""
    try:
        host = urlparse(url).netloc or url
        host = re.sub(r"^www\.", "", host).lower()
        # strip port
        host = host.split(":")[0]
        return host
    except Exception:
        return ""


def _classify_payment(blob: str) -> str:
    """Return the matching payment folder name, or '' if not a receipt."""
    lower = blob.lower()
    for name, patterns in PAYMENT_REGISTRY:
        if any(p in lower for p in patterns):
            return name
    return ""


def _has_receipt_filename(path: Path) -> bool:
    stem = path.stem.lower().replace("-", " ").replace("_", " ")
    return any(kw in stem for kw in RECEIPT_FILENAME_KEYWORDS)


def _safe_dest(dest_folder: Path, original: Path, index: int) -> Path:
    """Return a collision-free destination path."""
    candidate = dest_folder / original.name
    if not candidate.exists():
        return candidate
    return dest_folder / f"{original.stem}_{index}{original.suffix}"


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def scan_images(folder: Path, recursive: bool = True) -> list[Path]:
    """Return all image files under *folder*."""
    pattern = "**/*" if recursive else "*"
    return [
        p for p in folder.glob(pattern)
        if p.is_file() and p.suffix.lower() in IMAGE_EXTS
    ]


def process_images(
    folder: Path,
    output_dir: Path,
    recursive: bool = True,
    sort_payments: bool = True,
    copy_not_move: bool = False,
    progress_cb=None,  # callable(done: int, total: int, msg: str) | None
) -> TagResult:
    """Main entry point — scan, tag, sort, and catalog all images under *folder*.

    Parameters
    ----------
    folder:         Root folder to scan.
    output_dir:     Where to write sorted subfolders + catalog CSV.
    recursive:      Whether to recurse into subfolders.
    sort_payments:  Move payment receipts into ``output_dir/payments/<Type>/``.
    copy_not_move:  If True, copy files; if False, move them.
    progress_cb:    Optional callback for progress updates.
    """
    result = TagResult()
    images = scan_images(folder, recursive)
    result.scanned = len(images)

    if not images:
        return result

    catalog_rows: list[dict] = []

    for i, img_path in enumerate(images):
        if progress_cb:
            progress_cb(i, len(images), img_path.name)

        rec = ImageRecord(path=img_path)
        try:
            # --- 1. Zone.Identifier (Windows download source) ---
            zone = _read_zone(img_path)
            rec.source_url    = zone.get("hosturl", "") or zone.get("referringurl", "")
            rec.referring_url = zone.get("referringurl", "")
            if not rec.source_url:
                rec.source_url = rec.referring_url
            rec.source_domain = _domain(rec.source_url) or _domain(rec.referring_url)

            # --- 2. EXIF text fields ---
            rec.exif_text = _read_exif_text(img_path)

            # --- 3. Build tag set ---
            tags: set[str] = set()
            if rec.source_domain:
                tags.add(rec.source_domain)
            # Filename receipt keywords
            if _has_receipt_filename(img_path):
                tags.update(
                    kw for kw in RECEIPT_FILENAME_KEYWORDS
                    if kw in img_path.stem.lower()
                )

            rec.tags = sorted(tags)

            # --- 4. Classify payment type ---
            search_blob = " ".join([
                img_path.stem,
                rec.source_url,
                rec.referring_url,
                rec.exif_text,
            ])
            rec.payment_type = _classify_payment(search_blob)

            # If filename screams receipt but no specific type matched, use Receipt
            if not rec.payment_type and _has_receipt_filename(img_path):
                rec.payment_type = "Receipt"

            # --- 5. Choose destination folder ---
            if sort_payments and rec.payment_type:
                dest_folder = output_dir / "payments" / rec.payment_type
            elif rec.source_domain:
                dest_folder = output_dir / "by_source" / rec.source_domain
            else:
                dest_folder = output_dir / "untagged"

            dest_folder.mkdir(parents=True, exist_ok=True)
            dest = _safe_dest(dest_folder, img_path, i)

            # Skip if already in place
            if dest.resolve() != img_path.resolve():
                if copy_not_move:
                    shutil.copy2(img_path, dest)
                else:
                    shutil.move(str(img_path), dest)

            rec.dest_path = dest
            result.tagged += 1
            if rec.payment_type:
                result.payment_sorted += 1

        except Exception as exc:
            rec.error = str(exc)
            result.errors += 1

        result.records.append(rec)
        catalog_rows.append({
            "filename":       img_path.name,
            "original_path":  str(img_path),
            "dest_path":      str(rec.dest_path or ""),
            "source_url":     rec.source_url,
            "referring_url":  rec.referring_url,
            "source_domain":  rec.source_domain,
            "tags":           "|".join(rec.tags),
            "payment_type":   rec.payment_type,
            "exif_snippet":   rec.exif_text[:200],
            "error":          rec.error,
        })

    if progress_cb:
        progress_cb(len(images), len(images), "Writing catalog…")

    # --- 6. Write catalog CSV ---
    output_dir.mkdir(parents=True, exist_ok=True)
    catalog_path = output_dir / "image_tag_catalog.csv"
    fieldnames = [
        "filename", "original_path", "dest_path",
        "source_url", "referring_url", "source_domain",
        "tags", "payment_type", "exif_snippet", "error",
    ]
    with open(catalog_path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(catalog_rows)

    return result
