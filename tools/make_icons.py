"""Rasterise static/icon.svg into the PNG sizes a PWA install actually requires.

Chrome's install criteria want a 192px and a 512px icon, and iOS ignores the web manifest
entirely - it uses <link rel="apple-touch-icon">. Neither accepts an SVG reliably, so the
same artwork is drawn here directly.

Pure stdlib on purpose: zlib and struct only, no Pillow, so `pip install` stays a four-line
file and this keeps working on a fresh machine.

    python tools/make_icons.py
"""
from __future__ import annotations

import math
import struct
import zlib
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "jobquest" / "static"

# Colours lifted straight from icon.svg / app.css.
BG = (0x0F, 0x12, 0x18)
TRACK = (0x26, 0x2E, 0x3B)
GOOD = (0x3F, 0xBF, 0x7F)
TEXT = (0xE6, 0xEA, 0xF2)

# Geometry in the SVG's own 64-unit space.
VIEW = 64.0
CX = CY = 32.0
RING_R = 20.0
RING_W = 7.0
CORNER = 14.0
ARC_DEG = 88.0 / (2 * math.pi * RING_R) * 360.0   # stroke-dasharray "88 126"
CHECK = ((25.0, 32.5), (30.0, 37.5), (40.0, 26.5))
CHECK_W = 4.0


def _rounded_rect(x: float, y: float, half: float, radius: float) -> float:
    """Signed distance to a rounded square centred on the viewbox. Negative = inside."""
    qx, qy = abs(x - CX) - (half - radius), abs(y - CY) - (half - radius)
    outside = math.hypot(max(qx, 0.0), max(qy, 0.0))
    return outside + min(max(qx, qy), 0.0) - radius


def _segment_distance(px, py, ax, ay, bx, by) -> float:
    vx, vy = bx - ax, by - ay
    wx, wy = px - ax, py - ay
    denom = vx * vx + vy * vy
    t = 0.0 if denom == 0 else max(0.0, min(1.0, (wx * vx + wy * vy) / denom))
    return math.hypot(px - (ax + t * vx), py - (ay + t * vy))


def _sample(x: float, y: float, art_scale: float, maskable: bool) -> tuple[int, int, int, int]:
    """Colour of one sub-sample point, painter's algorithm, in SVG units."""
    if maskable:
        # Platforms crop a maskable icon to their own shape, so the background must bleed
        # to every edge - a rounded rect with transparent corners would get clipped into
        # visible notches. The artwork shrinks into the middle 80% "safe zone" instead.
        colour = BG
    else:
        if _rounded_rect(x, y, VIEW / 2, CORNER) > 0:
            return (0, 0, 0, 0)
        colour = BG

    # art_scale > 1 samples the artwork from further out, which draws it smaller.
    x = CX + (x - CX) * art_scale
    y = CY + (y - CY) * art_scale

    dx, dy = x - CX, y - CY
    dist = math.hypot(dx, dy)
    half_w = RING_W / 2
    on_ring = abs(dist - RING_R) <= half_w
    if on_ring:
        colour = TRACK
        # Arc starts at 12 o'clock and sweeps clockwise (SVG rotate(-90) on a circle).
        ang = math.degrees(math.atan2(dx, -dy)) % 360.0
        if ang <= ARC_DEG:
            colour = GOOD
    if not on_ring or colour is TRACK:
        # Round line caps on the progress arc.
        for deg in (0.0, ARC_DEG):
            r = math.radians(deg)
            if math.hypot(x - (CX + RING_R * math.sin(r)),
                          y - (CY - RING_R * math.cos(r))) <= half_w:
                colour = GOOD
                break

    for (ax, ay), (bx, by) in zip(CHECK, CHECK[1:]):
        if _segment_distance(x, y, ax, ay, bx, by) <= CHECK_W / 2:
            return (*TEXT, 255)

    return (*colour, 255)


def render(size: int, samples: int = 3, art_scale: float = 1.0,
           maskable: bool = False) -> bytes:
    """Supersampled RGBA rows for one icon."""
    rows = []
    step = VIEW / size
    sub = step / samples
    for py in range(size):
        row = bytearray()
        for px in range(size):
            r = g = b = a = 0
            for sy in range(samples):
                y = (py + 0.5) * step + (sy - (samples - 1) / 2) * sub
                for sx in range(samples):
                    x = (px + 0.5) * step + (sx - (samples - 1) / 2) * sub
                    cr, cg, cb, ca = _sample(x, y, art_scale, maskable)
                    r += cr * ca; g += cg * ca; b += cb * ca; a += ca
            if a:
                row += bytes((round(r / a), round(g / a), round(b / a),
                              round(a / (samples * samples))))
            else:
                row += b"\0\0\0\0"
        rows.append(bytes(row))
    return b"".join(b"\0" + r for r in rows)   # filter byte 0 per scanline


def write_png(path: Path, size: int, **kw) -> None:
    raw = render(size, **kw)

    def chunk(tag: bytes, data: bytes) -> bytes:
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    png = (b"\x89PNG\r\n\x1a\n"
           + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(raw, 9))
           + chunk(b"IEND", b""))
    path.write_bytes(png)
    print(f"  {path.name:22} {size}x{size}  {len(png):>7,} bytes")


if __name__ == "__main__":
    print("Rendering PWA icons into", OUT)
    write_png(OUT / "icon-192.png", 192)
    write_png(OUT / "icon-512.png", 512, samples=2)
    # Maskable: platforms crop to a circle/squircle, so keep the art inside the safe zone.
    write_png(OUT / "icon-maskable-512.png", 512, samples=2, art_scale=1.25, maskable=True)
    write_png(OUT / "apple-touch-icon.png", 180)
    print("Done.")
