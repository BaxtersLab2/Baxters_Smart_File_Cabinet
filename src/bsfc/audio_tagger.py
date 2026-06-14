"""Audio genre tagger engine — three-layer genre resolution, sorts by genre folder.

Layer 1  — Read existing metadata tags (ID3 / FLAC / OGG / APE / M4A) via mutagen.
           Most ripped or purchased music already has a Genre field.  Free, instant.

Layer 2  — MusicBrainz API lookup by artist + recording title.
           Free, no API key, ~1 req/sec rate-limit respected via throttle.

Layer 3  — Ask local LLM (OpenAI-compatible endpoint from the GGUF chatbox server).
           Pass artist + album + title as a text prompt, parse genre tags from reply.
           Works with any model loaded in llama-server — no separate audio model needed.

NOTE:  A true "listening model" that classifies genre from raw audio waveforms
       (e.g. essentia-tensorflow, musicnn) would require a non-GGUF Python ML
       service and is outside the current scope.  Layer 3 covers the vast
       majority of cases via the LLM's music knowledge.
"""

from __future__ import annotations

import csv
import re
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

AUDIO_EXTS: set[str] = {
    ".mp3", ".flac", ".ogg", ".opus", ".m4a", ".aac",
    ".wav", ".wv", ".ape", ".mpc", ".aiff", ".aif",
    ".wma", ".alac", ".dsf", ".dff",
}

# Normalize common variant spellings to canonical folder names
GENRE_NORMALISE: dict[str, str] = {
    "rnb": "R&B",
    "r&b": "R&B",
    "rhythm and blues": "R&B",
    "hip-hop": "Hip-Hop",
    "hiphop": "Hip-Hop",
    "hip hop": "Hip-Hop",
    "rap": "Hip-Hop",
    "trap": "Hip-Hop",
    "edm": "Electronic",
    "electronic": "Electronic",
    "electronica": "Electronic",
    "techno": "Electronic",
    "house": "Electronic",
    "trance": "Electronic",
    "dubstep": "Electronic",
    "drum and bass": "Electronic",
    "dnb": "Electronic",
    "dance": "Electronic",
    "classical": "Classical",
    "opera": "Classical",
    "orchestral": "Classical",
    "jazz": "Jazz",
    "blues": "Blues",
    "soul": "Soul",
    "funk": "Funk",
    "gospel": "Gospel",
    "reggae": "Reggae",
    "ska": "Reggae",
    "pop": "Pop",
    "indie pop": "Indie",
    "indie": "Indie",
    "alternative": "Alternative",
    "alt-rock": "Alternative",
    "rock": "Rock",
    "classic rock": "Rock",
    "hard rock": "Rock",
    "punk": "Punk",
    "punk rock": "Punk",
    "metal": "Metal",
    "heavy metal": "Metal",
    "death metal": "Metal",
    "country": "Country",
    "bluegrass": "Country",
    "folk": "Folk",
    "world": "World",
    "latin": "Latin",
    "salsa": "Latin",
    "bossa nova": "Latin",
    "ambient": "Ambient",
    "lo-fi": "Lo-Fi",
    "lofi": "Lo-Fi",
    "new age": "New Age",
    "soundtrack": "Soundtrack",
    "score": "Soundtrack",
    "film score": "Soundtrack",
    "comedy": "Comedy",
    "spoken word": "Spoken Word",
    "podcast": "Spoken Word",
    "audiobook": "Spoken Word",
}

UNKNOWN_GENRE = "Unknown"
MB_API = "https://musicbrainz.org/ws/2"
MB_HEADERS = {"User-Agent": "BaxterSmartFileCabinet/1.0 (local-use)"}


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------

@dataclass
class AudioRecord:
    path: Path
    title: str = ""
    artist: str = ""
    album: str = ""
    year: str = ""
    raw_genre: str = ""
    resolved_genre: str = ""
    genre_source: str = ""   # "tag" | "musicbrainz" | "llm" | "filename" | "unknown"
    dest_path: Path | None = None
    error: str = ""


@dataclass
class AudioTagResult:
    scanned: int = 0
    tagged: int = 0
    from_tag: int = 0
    from_mb: int = 0
    from_llm: int = 0
    from_filename: int = 0
    unknown: int = 0
    errors: int = 0
    records: list[AudioRecord] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Layer 1: mutagen metadata reader
# ---------------------------------------------------------------------------

def _read_audio_tags(path: Path) -> dict[str, str]:
    """Return dict with keys: title, artist, album, year, genre (all str)."""
    out = {"title": "", "artist": "", "album": "", "year": "", "genre": ""}
    try:
        from mutagen import File as MutaFile
        f = MutaFile(path, easy=True)
        if f is None:
            return out

        def _get(key: str) -> str:
            val = f.get(key, [])
            return str(val[0]).strip() if val else ""

        out["title"]  = _get("title")
        out["artist"] = _get("artist")
        out["album"]  = _get("album")
        out["year"]   = _get("date")[:4] if _get("date") else ""
        out["genre"]  = _get("genre")
    except Exception:
        pass
    return out


# ---------------------------------------------------------------------------
# Layer 2: MusicBrainz lookup
# ---------------------------------------------------------------------------

_mb_last_call: float = 0.0


def _mb_lookup(artist: str, title: str) -> str:
    """Query MusicBrainz for genre/tags by artist + recording title.

    Returns a comma-separated genre string, or '' on miss/error.
    Throttles to ≤1 req/sec as required by MusicBrainz ToS.
    """
    if not artist and not title:
        return ""
    global _mb_last_call
    elapsed = time.monotonic() - _mb_last_call
    if elapsed < 1.1:
        time.sleep(1.1 - elapsed)
    _mb_last_call = time.monotonic()

    try:
        import urllib.request
        import urllib.parse
        import json

        query_parts: list[str] = []
        if artist:
            query_parts.append(f'artist:"{artist}"')
        if title:
            query_parts.append(f'recording:"{title}"')
        query = " AND ".join(query_parts)
        params = urllib.parse.urlencode({"query": query, "fmt": "json", "limit": "1"})
        url = f"{MB_API}/recording?{params}"

        req = urllib.request.Request(url, headers=MB_HEADERS)
        with urllib.request.urlopen(req, timeout=6) as resp:
            data = json.loads(resp.read())

        recordings = data.get("recordings", [])
        if not recordings:
            return ""

        rec = recordings[0]
        # Recording-level tags
        tags = [t["name"] for t in rec.get("tags", []) if t.get("count", 0) > 0]
        # Release group genre tags as fallback
        if not tags:
            for rg in rec.get("releases", []):
                for t in rg.get("release-group", {}).get("tags", []):
                    if t.get("count", 0) > 0:
                        tags.append(t["name"])
        return ", ".join(tags[:4])  # top 4 tags max

    except Exception:
        return ""


# ---------------------------------------------------------------------------
# Layer 3: LLM genre oracle
# ---------------------------------------------------------------------------

_LLM_SYSTEM = (
    "You are a music genre expert. "
    "Given a track's metadata, return ONLY a comma-separated list of 1-3 genre labels. "
    "Be specific. Do not explain, do not add any other text."
)

_LLM_TEMPLATE = "Artist: {artist}\nAlbum: {album}\nTitle: {title}\nYear: {year}"


def _llm_genre(artist: str, album: str, title: str, year: str, endpoint: str) -> str:
    """Ask a local OpenAI-compatible LLM endpoint for genre labels.

    Returns a comma-separated genre string, or '' on error.
    """
    if not endpoint or not (artist or title):
        return ""
    try:
        import json
        import urllib.request

        prompt = _LLM_TEMPLATE.format(artist=artist, album=album, title=title, year=year)
        payload = json.dumps({
            "model": "local",
            "messages": [
                {"role": "system", "content": _LLM_SYSTEM},
                {"role": "user",   "content": prompt},
            ],
            "max_tokens": 40,
            "temperature": 0.0,
        }).encode()

        req = urllib.request.Request(
            endpoint.rstrip("/") + "/chat/completions",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read())

        text = data["choices"][0]["message"]["content"].strip()
        # Strip markdown, quotes, leading "Genre:" labels
        text = re.sub(r"^(genre[s]?:?\s*)", "", text, flags=re.IGNORECASE)
        text = text.strip('"\'`* ')
        return text
    except Exception:
        return ""


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _normalise_genre(raw: str) -> str:
    """Map a raw genre string to a canonical folder-safe name."""
    if not raw:
        return UNKNOWN_GENRE
    # Take first entry if comma-separated
    first = raw.split(",")[0].strip()
    key = first.lower().strip()
    return GENRE_NORMALISE.get(key, first.title())  # title-case unknown values


def _safe_dest(dest_folder: Path, original: Path, index: int) -> Path:
    candidate = dest_folder / original.name
    if not candidate.exists():
        return candidate
    return dest_folder / f"{original.stem}_{index}{original.suffix}"


def scan_audio(folder: Path, recursive: bool = True) -> list[Path]:
    pattern = "**/*" if recursive else "*"
    return [
        p for p in folder.glob(pattern)
        if p.is_file() and p.suffix.lower() in AUDIO_EXTS
    ]


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def process_audio(
    folder: Path,
    output_dir: Path,
    recursive: bool = True,
    use_musicbrainz: bool = True,
    llm_endpoint: str = "",        # e.g. "http://127.0.0.1:8080/v1"
    copy_not_move: bool = False,
    progress_cb=None,
) -> AudioTagResult:
    """Scan folder, resolve genre via 3-layer stack, sort into genre subfolders.

    Parameters
    ----------
    folder:           Root folder to scan.
    output_dir:       Where sorted subfolders + catalog CSV will be written.
    recursive:        Recurse into subfolders.
    use_musicbrainz:  Query MusicBrainz when tag has no genre.
    llm_endpoint:     OpenAI-compat base URL for LLM genre oracle (optional).
                      Typically "http://127.0.0.1:8080/v1" for the chatbox server.
    copy_not_move:    Copy files; keep originals in place if True.
    progress_cb:      callable(done, total, msg) for UI progress updates.
    """
    result = AudioTagResult()
    files = scan_audio(folder, recursive)
    result.scanned = len(files)

    if not files:
        return result

    catalog_rows: list[dict] = []

    for i, path in enumerate(files):
        if progress_cb:
            progress_cb(i, len(files), path.name)

        rec = AudioRecord(path=path)
        try:
            # ── Layer 1: existing tags ────────────────────────────────────
            tags = _read_audio_tags(path)
            rec.title  = tags["title"]  or path.stem
            rec.artist = tags["artist"]
            rec.album  = tags["album"]
            rec.year   = tags["year"]
            rec.raw_genre = tags["genre"]

            if rec.raw_genre:
                rec.resolved_genre = _normalise_genre(rec.raw_genre)
                rec.genre_source   = "tag"
                result.from_tag   += 1

            # ── Layer 2: MusicBrainz ──────────────────────────────────────
            if not rec.resolved_genre and use_musicbrainz and (rec.artist or rec.title):
                mb_genre = _mb_lookup(rec.artist, rec.title)
                if mb_genre:
                    rec.raw_genre      = mb_genre
                    rec.resolved_genre = _normalise_genre(mb_genre)
                    rec.genre_source   = "musicbrainz"
                    result.from_mb    += 1

            # ── Layer 3: LLM oracle ───────────────────────────────────────
            if not rec.resolved_genre and llm_endpoint:
                llm_genre = _llm_genre(
                    rec.artist, rec.album, rec.title, rec.year, llm_endpoint
                )
                if llm_genre:
                    rec.raw_genre      = llm_genre
                    rec.resolved_genre = _normalise_genre(llm_genre)
                    rec.genre_source   = "llm"
                    result.from_llm   += 1

            # ── Fallback: unknown ─────────────────────────────────────────
            if not rec.resolved_genre:
                rec.resolved_genre = UNKNOWN_GENRE
                rec.genre_source   = "unknown"
                result.unknown    += 1

            # ── Sort into genre subfolder ─────────────────────────────────
            genre_folder = output_dir / rec.resolved_genre
            genre_folder.mkdir(parents=True, exist_ok=True)
            dest = _safe_dest(genre_folder, path, i)

            if dest.resolve() != path.resolve():
                if copy_not_move:
                    shutil.copy2(path, dest)
                else:
                    shutil.move(str(path), dest)

            rec.dest_path  = dest
            result.tagged += 1

        except Exception as exc:
            rec.error      = str(exc)
            result.errors += 1

        result.records.append(rec)
        catalog_rows.append({
            "filename":        path.name,
            "original_path":   str(path),
            "dest_path":       str(rec.dest_path or ""),
            "title":           rec.title,
            "artist":          rec.artist,
            "album":           rec.album,
            "year":            rec.year,
            "raw_genre":       rec.raw_genre,
            "resolved_genre":  rec.resolved_genre,
            "genre_source":    rec.genre_source,
            "error":           rec.error,
        })

    if progress_cb:
        progress_cb(len(files), len(files), "Writing catalog…")

    output_dir.mkdir(parents=True, exist_ok=True)
    catalog_path = output_dir / "audio_genre_catalog.csv"
    fieldnames = [
        "filename", "original_path", "dest_path",
        "title", "artist", "album", "year",
        "raw_genre", "resolved_genre", "genre_source", "error",
    ]
    with open(catalog_path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(catalog_rows)

    return result
