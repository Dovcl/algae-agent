#!/usr/bin/env python3
"""Build Windows and macOS launcher icons from the supplied ALGENT artwork (requires Pillow and NumPy)."""
from __future__ import annotations

import argparse
import io
from pathlib import Path
import struct

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
SIZES = (16, 20, 24, 32, 40, 48, 64, 96, 128, 256)


def transparent_artwork(artwork: Image.Image) -> Image.Image:
    """Desktop icon: turn the white background and the soft ground shadow transparent.

    Light or grey pixels connected to the border are unmixed from white (color to alpha),
    so anti-aliased edges stay clean on dark wallpapers. The white highlight inside the
    wave is enclosed by the artwork and stays opaque. The result is cropped to the
    artwork with a 2% margin on each side.
    """
    import numpy as np

    rgb = np.asarray(artwork.convert("RGB")).astype(np.float32)
    low, high = rgb.min(axis=2), rgb.max(axis=2)
    background = (low >= 170) | ((high - low <= 60) & (low >= 120))
    region = Image.fromarray((background * 255).astype(np.uint8), "L").copy()
    ImageDraw.floodfill(region, (0, 0), 128)
    outer = np.asarray(region) == 128
    alpha = np.ones(low.shape, np.float32)
    alpha[outer] = (255 - low[outer]) / 255
    alpha[alpha < 4 / 255] = 0  # The supplied background is 253-255, not pure white.
    keep = np.maximum(alpha, 1e-6)[..., None]
    color = np.where(outer[..., None], (rgb - 255 * (1 - keep)) / keep, rgb).clip(0, 255)
    image = Image.fromarray(np.dstack([color, alpha * 255]).round().astype(np.uint8), "RGBA")
    left, top, right, bottom = Image.fromarray(((alpha > 0.15) * 255).astype(np.uint8)).getbbox()
    side = round(max(right - left, bottom - top) * 1.04)
    x, y = round((left + right - side) / 2), round((top + bottom - side) / 2)
    return image.crop((x, y, x + side, y + side))


def bmp_entry(image: Image.Image) -> bytes:
    width, height = image.size
    header = struct.pack("<IiiHHIIiiII", 40, width, height * 2, 1, 32, 0, 0, 0, 0, 0, 0)
    pixels = bytearray()
    for row in range(height - 1, -1, -1):
        for column in range(width):
            r, g, b, a = image.getpixel((column, row))
            pixels += bytes((b, g, r, a))
    mask = bytes(((width + 31) // 32) * 4 * height)  # Alpha channel is authoritative.
    return header + bytes(pixels) + mask


def png_entry(image: Image.Image) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format="PNG", optimize=True)
    return buffer.getvalue()


def build(source: Image.Image, target: Path) -> None:
    images = [source.resize((size, size), getattr(Image, "Resampling", Image).LANCZOS) for size in SIZES]
    payloads = [png_entry(image) if image.width >= 256 else bmp_entry(image) for image in images]
    offset = 6 + 16 * len(images)
    directory = b""
    for image, payload in zip(images, payloads):
        side = image.width % 256  # The ICO directory stores 256 as 0.
        directory += struct.pack("<BBBBHHII", side, side, 0, 0, 1, 32, len(payload), offset)
        offset += len(payload)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(struct.pack("<HHH", 0, 1, len(images)) + directory + b"".join(payloads))
    print(f"Created {target}: {target.stat().st_size} bytes, sizes {', '.join(map(str, SIZES))}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--output", type=Path, default=ROOT / "assets/ALGENT.ico")
    parser.add_argument("--icns", type=Path, default=ROOT / "ALGENT.app/Contents/Resources/ALGENT.icns")
    args = parser.parse_args()
    with Image.open(ROOT / "assets/ALGENT_Icon.png") as image:
        artwork = image.convert("RGB")
    # Windows Desktop shortcut: transparent background so it sits on any wallpaper.
    build(transparent_artwork(artwork), args.output)
    # macOS app icon keeps the white tile, with the same framing as the web icon.
    args.icns.parent.mkdir(parents=True, exist_ok=True)
    artwork.crop((81, 99, 1137, 1155)).convert("RGBA").save(args.icns, format="ICNS")


if __name__ == "__main__":
    main()
