#!/usr/bin/env python3
"""
Cross-platform .deb builder for Baxters Smart File Cabinet.

A Debian package is just an `ar` archive containing, in order:
    debian-binary       (text: "2.0\n")
    control.tar.gz      (./control, ./postinst, ./md5sums)
    data.tar.gz         (the installed filesystem tree: ./usr/...)

This reproduces what `make deb` / `dpkg-deb --build` does, but in pure Python so
it runs on Windows (no dpkg-deb / make / fakeroot required). It (re)stages
deb_build/ from the *current* src/ so the artifact never goes stale.

Usage:  python packaging/build_deb.py
Output: bsfc_1.0.0_all.deb at the project root.
"""
from __future__ import annotations

import gzip
import hashlib
import io
import shutil
import tarfile
import time
from pathlib import Path

APP_NAME = "bsfc"
VERSION = "1.0.0"
DEB_NAME = f"{APP_NAME}_{VERSION}_all.deb"

ROOT = Path(__file__).resolve().parent.parent
PKG = ROOT / "packaging"
BUILD = ROOT / "deb_build"

# (mode, dir-mode) conventions
FILE_MODE = 0o644
EXEC_MODE = 0o755
DIR_MODE = 0o755


def _ignore_pycache(_dir: str, names: list[str]) -> set[str]:
    return {n for n in names if n in ("__pycache__",) or n.endswith(".pyc")}


def stage() -> None:
    """Recreate deb_build/ from the current sources (mirrors the Makefile layout)."""
    if BUILD.exists():
        shutil.rmtree(BUILD)

    (BUILD / "DEBIAN").mkdir(parents=True)
    pkg_dst = BUILD / "usr" / "lib" / APP_NAME / "src"
    pkg_dst.mkdir(parents=True)
    (BUILD / "usr" / "bin").mkdir(parents=True)
    (BUILD / "usr" / "share" / "applications").mkdir(parents=True)
    icon48 = BUILD / "usr" / "share" / "icons" / "hicolor" / "48x48" / "apps"
    icon128 = BUILD / "usr" / "share" / "icons" / "hicolor" / "128x128" / "apps"
    icon48.mkdir(parents=True)
    icon128.mkdir(parents=True)

    # Package source (exclude bytecode caches)
    shutil.copytree(ROOT / "src" / "bsfc", pkg_dst / "bsfc", ignore=_ignore_pycache)

    # Launcher, desktop entry, control + maintainer scripts
    shutil.copy2(PKG / "bsfc", BUILD / "usr" / "bin" / APP_NAME)
    shutil.copy2(PKG / "bsfc.desktop", BUILD / "usr" / "share" / "applications" / "bsfc.desktop")
    shutil.copy2(PKG / "DEBIAN" / "control", BUILD / "DEBIAN" / "control")
    shutil.copy2(PKG / "DEBIAN" / "postinst", BUILD / "DEBIAN" / "postinst")

    # Icons (best-effort)
    for src, dst in (
        (PKG / "icons" / "bsfc_48x48.png", icon48 / "bsfc.png"),
        (PKG / "icons" / "bsfc_128x128.png", icon128 / "bsfc.png"),
    ):
        if src.exists():
            shutil.copy2(src, dst)


def _is_exec(rel_posix: str) -> bool:
    return rel_posix in ("usr/bin/bsfc",) or rel_posix.startswith("DEBIAN/postinst")


def _tar_filter_factory(strip_prefix: Path):
    def _filter(ti: tarfile.TarInfo) -> tarfile.TarInfo:
        ti.uid = ti.gid = 0
        ti.uname = ti.gname = "root"
        ti.mtime = int(time.time())
        rel = ti.name.lstrip("./")
        if ti.isdir():
            ti.mode = DIR_MODE
        elif _is_exec(rel):
            ti.mode = EXEC_MODE
        else:
            ti.mode = FILE_MODE
        return ti
    return _filter


def _make_targz(members: list[tuple[Path, str]]) -> bytes:
    """Build a deterministic .tar.gz from (path, arcname) pairs."""
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w") as tar:
        flt = _tar_filter_factory(BUILD)
        for path, arcname in members:
            tar.add(path, arcname=arcname, recursive=False, filter=flt)
    return gzip.compress(raw.getvalue(), mtime=0)


def _walk(base: Path, prefix: str) -> list[tuple[Path, str]]:
    """Return (path, arcname) for base and everything under it, dirs before files."""
    out: list[tuple[Path, str]] = []
    for p in sorted(base.rglob("*")):
        rel = p.relative_to(base).as_posix()
        out.append((p, f"{prefix}/{rel}"))
    return out


def build_data_targz() -> bytes:
    members: list[tuple[Path, str]] = []
    for top in ("usr",):
        base = BUILD / top
        members.append((base, f"./{top}"))
        members.extend(_walk(base, f"./{top}"))
    return _make_targz(members)


def build_control_targz() -> bytes:
    # md5sums over the data files
    lines = []
    for p in sorted((BUILD / "usr").rglob("*")):
        if p.is_file():
            digest = hashlib.md5(p.read_bytes()).hexdigest()
            rel = p.relative_to(BUILD).as_posix()
            lines.append(f"{digest}  {rel}")
    md5sums = ("\n".join(lines) + "\n").encode()
    (BUILD / "DEBIAN" / "md5sums").write_bytes(md5sums)

    members = [
        (BUILD / "DEBIAN" / "control", "./control"),
        (BUILD / "DEBIAN" / "postinst", "./postinst"),
        (BUILD / "DEBIAN" / "md5sums", "./md5sums"),
    ]
    return _make_targz(members)


def _ar_member(name: str, data: bytes, mtime: int) -> bytes:
    header = (
        f"{name:<16}{mtime:<12}{0:<6}{0:<6}{'100644':<8}{len(data):<10}`\n"
    ).encode()
    out = header + data
    if len(data) % 2 == 1:
        out += b"\n"  # ar members are padded to an even length
    return out


def build_deb() -> Path:
    stage()
    control_gz = build_control_targz()
    data_gz = build_data_targz()
    mtime = int(time.time())

    deb = ROOT / DEB_NAME
    with deb.open("wb") as fh:
        fh.write(b"!<arch>\n")
        fh.write(_ar_member("debian-binary", b"2.0\n", mtime))
        fh.write(_ar_member("control.tar.gz", control_gz, mtime))
        fh.write(_ar_member("data.tar.gz", data_gz, mtime))
    return deb


if __name__ == "__main__":
    out = build_deb()
    print(f"Built: {out.name} ({out.stat().st_size} bytes)")
