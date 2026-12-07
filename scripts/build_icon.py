#!/usr/bin/env python3
"""Rebuild assets/algae-agent.ico from the UI favicon's wave mark.

Development tool only (requires Pillow); end users never run it. The geometry
and colours follow assets/algae-agent.svg, a copy of the UI favicon (viewBox
28x28). Sizes up to 20 px use thicker strokes so the two waves stay apart.
Entries below 256 px are 32-bit BMP and the 256 px entry is PNG, the layout
Windows Explorer and shortcut icons read on every supported version.
"""
from __future__ import annotations

import argparse
import io
from pathlib import Path
import struct

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
BACKGROUND = (0x14, 0x14, 0x13, 255)
WAVE_TOP = (0xFA, 0xF9, 0xF5, 255)
WAVE_BOTTOM = (0xCF, 0xC6, 0xBA, 255)
SIZES = (16, 20, 24, 32, 40, 48, 64, 96, 128, 256)
SUPERSAMPLE = 8


def cubic(p0, p1, p2, p3, steps=400):
    for i in range(steps + 1):
        t = i / steps
        u = 1 - t
        yield (u**3 * p0[0] + 3 * u * u * t * p1[0] + 3 * u * t * t * p2[0] + t**3 * p3[0],
               u**3 * p0[1] + 3 * u * u * t * p1[1] + 3 * u * t * t * p2[1] + t**3 * p3[1])


def wave(y: float):
    # SVG path "M6.5 y c2.5-2 5-2 7.5 0 s5 2 7.5 0" in absolute coordinates.
    yield from cubic((6.5, y), (9, y - 2), (11.5, y - 2), (14, y))
    yield from cubic((14, y), (16.5, y + 2), (19, y + 2), (21.5, y))


def render(size: int) -> Image.Image:
    if size <= 20:
        stroke, margin = 3.0, 0.0
    elif size <= 40:
        stroke, margin = 2.6, 0.5
    else:
        stroke, margin = 2.0, 1.0
    canvas = size * SUPERSAMPLE
    image = Image.new("RGBA", (canvas, canvas), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    span = 28 - 2 * margin
    scale = canvas / 28

    def point(x, y):
        return ((margin + x * span / 28) * scale, (margin + y * span / 28) * scale)

    draw.rounded_rectangle([point(0, 0), point(28, 28)], radius=7 * span / 28 * scale, fill=BACKGROUND)
    radius = stroke / 2 * span / 28 * scale
    for y, colour in ((11.5, WAVE_TOP), (17, WAVE_BOTTOM)):
        for x, wave_y in wave(y):
            cx, cy = point(x, wave_y)
            draw.ellipse([cx - radius, cy - radius, cx + radius, cy + radius], fill=colour)
    return image.resize((size, size), Image.LANCZOS)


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


def build(target: Path) -> None:
    images = [render(size) for size in SIZES]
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
    parser.add_argument("--output", type=Path, default=ROOT / "assets/algae-agent.ico")
    build(parser.parse_args().output)


if __name__ == "__main__":
    main()
