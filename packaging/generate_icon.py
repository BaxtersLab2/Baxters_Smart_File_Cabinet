#!/usr/bin/env python3
"""
Generate a minimal placeholder icon for BSFC packaging.
Run once during the deb build: python3 packaging/generate_icon.py
Requires Pillow.
"""
from pathlib import Path

ICON_DIR = Path(__file__).parent / "icons"
ICON_DIR.mkdir(parents=True, exist_ok=True)

try:
    from PIL import Image, ImageDraw, ImageFont

    for size in (16, 32, 48, 128):
        img = Image.new("RGBA", (size, size), (30, 100, 200, 255))
        draw = ImageDraw.Draw(img)
        # Draw a simple white "B" in the centre
        font_size = max(size // 2, 8)
        try:
            font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", font_size)
        except (OSError, AttributeError):
            font = ImageFont.load_default()
        text = "B"
        bbox = draw.textbbox((0, 0), text, font=font)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        x = (size - tw) // 2
        y = (size - th) // 2
        draw.text((x, y), text, fill=(255, 255, 255, 255), font=font)
        out = ICON_DIR / f"bsfc_{size}x{size}.png"
        img.save(out, "PNG")
        print(f"  Generated {out}")

    # Copy 48×48 as the canonical icon
    import shutil
    shutil.copy(ICON_DIR / "bsfc_48x48.png", ICON_DIR / "bsfc.png")
    print("  Icon generation complete.")

except ImportError:
    # Pillow not available — create a 1×1 placeholder so the build doesn't fail
    import struct, zlib

    def _minimal_png(path: Path) -> None:
        """Write a 1×1 white PNG without Pillow."""
        def chunk(name, data):
            c = struct.pack(">I", len(data)) + name + data
            crc = zlib.crc32(name + data) & 0xFFFFFFFF
            return c + struct.pack(">I", crc)

        ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
        idat_raw = b"\x00\xFF\xFF\xFF"  # filter=None, RGB white
        data = (
            b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", zlib.compress(idat_raw))
            + chunk(b"IEND", b"")
        )
        path.write_bytes(data)

    for _size in (16, 32, 48, 128):
        _minimal_png(ICON_DIR / f"bsfc_{_size}x{_size}.png")
    _minimal_png(ICON_DIR / "bsfc.png")
    print("  Pillow not available — placeholder 1×1 icons written.")
