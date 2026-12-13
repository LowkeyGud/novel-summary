"""Generate the NovelSummary logo icons.

Pure Python stdlib (zlib + struct, NO PIL): a white OPEN BOOK with a summary
sparkle, on an indigo→violet rounded-square gradient. Shapes are rasterized
analytically (point-in-polygon / signed-distance) at 4x supersampling and
box-downsampled, so edges stay smooth at every size without any imaging
dependency.

Outputs (src-tauri/icons/):
  32x32.png         32px   (bundle icon list)
  128x128.png       128px  (bundle icon list)
  128x128@2x.png    256px  (bundle icon list)
  icon.png          512px  (bundle icon list / store listing)
  icon.ico          multi-size ICO (16-256) — the WINDOW/TASKBAR icon: Tauri
                    embeds it into NovelSummary.exe's resources on Windows,
                    which is what the title bar and taskbar display.

Re-run any time: python scripts/gen-icons.py
"""

from __future__ import annotations

import struct
import zlib
from pathlib import Path

ICONS_DIR = Path(__file__).resolve().parent.parent / "src-tauri" / "icons"

#: Gradient stops (top → bottom of the rounded square).
_GRAD_TOP = (0x5B, 0x54, 0xF2)    # bright indigo
_GRAD_BOTTOM = (0x7C, 0x3A, 0xED) # violet

#: White glyph + a soft shadow tint under the book.
_WHITE = (255, 255, 255)

#: Supersampling factor (render at SS x target, box-downsample).
_SS = 4

#: Corner radius of the rounded square (fraction of the canvas).
_CORNER = 0.22


def _clamp(value: float) -> float:
    return max(0.0, min(1.0, value))


def _rounded_square_mask(px: float, py: float, size: float) -> float:
    """1 inside the rounded square, 0 outside (px/py in unit canvas coords).

    Standard rounded-box signed distance: q = |p - center| - (half - r),
    dist = length(max(q, 0)) + min(max(qx, qy), 0) - r.
    """
    r = _CORNER
    qx = abs(px - 0.5) - (0.5 - r)
    qy = abs(py - 0.5) - (0.5 - r)
    outside = (max(qx, 0.0) ** 2 + max(qy, 0.0) ** 2) ** 0.5
    inside = min(max(qx, qy), 0.0)
    dist = outside + inside - r
    # 1px feather at the target resolution scale.
    feather = 1.0 / size
    return _clamp(0.5 - dist / feather)


def _point_in_quad(px: float, py: float, quad) -> bool:
    """Even-odd point-in-polygon for one quad [(x, y), ...] in unit coords."""
    inside = False
    n = len(quad)
    for i in range(n):
        x1, y1 = quad[i]
        x2, y2 = quad[(i + 1) % n]
        if (y1 > py) != (y2 > py):
            x_at = x1 + (py - y1) * (x2 - x1) / (y2 - y1)
            if px < x_at:
                inside = not inside
    return inside


def _point_in_poly(px: float, py: float, poly) -> bool:
    """Even-odd point-in-polygon for any simple polygon [(x, y), ...]."""
    return _point_in_quad(px, py, poly)


#: Open-book glyph — the classic "book-open" silhouette: pages sweep UP from
#: the center gutter, the cover dips to a spine point at bottom center, and
#: thin punched slots read as text lines at >= 32px. Unit coordinates.
_LEFT_PAGE = [(0.48, 0.38), (0.16, 0.30), (0.16, 0.62), (0.48, 0.70)]
_RIGHT_PAGE = [(0.52, 0.38), (0.84, 0.30), (0.84, 0.62), (0.52, 0.70)]
#: (y0, y1, x0, x1) text-line slots, left page (right mirrors by symmetry).
_LEFT_SLOTS = (
    (0.40, 0.425, 0.21, 0.43),
    (0.49, 0.515, 0.23, 0.45),
)


def _book_mask(px: float, py: float) -> float:
    """1 inside the open-book glyph (two page quads), 0 outside."""
    in_left = _point_in_quad(px, py, _LEFT_PAGE)
    in_right = _point_in_quad(px, py, _RIGHT_PAGE)
    if not (in_left or in_right):
        return 0.0
    # Punch the "text line" slots (the gradient shows through).
    for y0, y1, x0, x1 in _LEFT_SLOTS:
        if y0 <= py <= y1 and (x0 <= px <= x1 or (0.99 - x1) <= px <= (0.99 - x0)):
            return 0.0
    return 1.0


#: 4-point summary sparkle (top-right): outer tips N/E/S/W, inner waist diagonals.
_SPARK_CX, _SPARK_CY, _SPARK_R, _SPARK_D = 0.76, 0.20, 0.105, 0.032
_SPARKLE_POLY = [
    (_SPARK_CX, _SPARK_CY - _SPARK_R),                      # N tip
    (_SPARK_CX + _SPARK_D, _SPARK_CY - _SPARK_D),           # NE waist
    (_SPARK_CX + _SPARK_R, _SPARK_CY),                      # E tip
    (_SPARK_CX + _SPARK_D, _SPARK_CY + _SPARK_D),           # SE waist
    (_SPARK_CX, _SPARK_CY + _SPARK_R),                      # S tip
    (_SPARK_CX - _SPARK_D, _SPARK_CY + _SPARK_D),           # SW waist
    (_SPARK_CX - _SPARK_R, _SPARK_CY),                      # W tip
    (_SPARK_CX - _SPARK_D, _SPARK_CY - _SPARK_D),           # NW waist
]


def _sparkle_mask(px: float, py: float) -> float:
    """1 inside the 4-point summary sparkle (top-right), 0 outside."""
    if _point_in_poly(px, py, _SPARKLE_POLY):
        return 1.0
    return 0.0


def _pixel_colors(px: float, py: float, size: float):
    """(r, g, b, a) coverage-blended color for one supersampled point."""
    bg = _rounded_square_mask(px, py, size)
    # Vertical gradient across the canvas.
    t = _clamp(py)
    r = _GRAD_TOP[0] + (_GRAD_BOTTOM[0] - _GRAD_TOP[0]) * t
    g = _GRAD_TOP[1] + (_GRAD_BOTTOM[1] - _GRAD_TOP[1]) * t
    b = _GRAD_TOP[2] + (_GRAD_BOTTOM[2] - _GRAD_TOP[2]) * t
    glyph = max(_book_mask(px, py), _sparkle_mask(px, py))
    # White glyph over the gradient (alpha coverage blend).
    out_a = bg
    out_r = r * (1 - glyph) + _WHITE[0] * glyph
    out_g = g * (1 - glyph) + _WHITE[1] * glyph
    out_b = b * (1 - glyph) + _WHITE[2] * glyph
    return out_r, out_g, out_b, out_a * 255.0


def render_rgba(size: int) -> bytes:
    """Render the logo to raw RGBA rows (size x size), supersampled."""
    ss = size * _SS
    acc = [0.0] * (size * size * 4)
    for sy in range(ss):
        # Map supersample pixel center → unit canvas coords.
        py = (sy + 0.5) / ss
        row_base = int(py * size) * size * 4
        for sx in range(ss):
            px = (sx + 0.5) / ss
            r, g, b, a = _pixel_colors(px, py, size)
            idx = row_base + int(px * size) * 4
            acc[idx] += r
            acc[idx + 1] += g
            acc[idx + 2] += b
            acc[idx + 3] += a
    factor = _SS * _SS
    rows = bytearray()
    for y in range(size):
        rows.append(0)  # filter: None
        for x in range(size):
            idx = (y * size + x) * 4
            a = acc[idx + 3] / factor
            if a <= 0.0001:
                rows += b"\x00\x00\x00\x00"
                continue
            # Un-premultiply the straight-alpha average for clean edges.
            r = acc[idx] / factor
            g = acc[idx + 1] / factor
            b = acc[idx + 2] / factor
            coverage = a / 255.0
            if coverage < 1.0:
                r /= coverage
                g /= coverage
                b /= coverage
            rows += bytes(
                (int(_clamp(r / 255.0) * 255 + 0.5),
                 int(_clamp(g / 255.0) * 255 + 0.5),
                 int(_clamp(b / 255.0) * 255 + 0.5),
                 int(a + 0.5))
            )
    return bytes(rows)


def _chunk(chunk_type: bytes, data: bytes) -> bytes:
    """One PNG chunk: length + type + data + CRC32 over type+data."""
    return (
        struct.pack(">I", len(data))
        + chunk_type
        + data
        + struct.pack(">I", zlib.crc32(chunk_type + data) & 0xFFFFFFFF)
    )


def write_png(size: int) -> bytes:
    """RGBA PNG (color type 6) of the rendered logo at ``size``."""
    ihdr = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    idat = zlib.compress(render_rgba(size), 9)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", ihdr)
        + _chunk(b"IDAT", idat)
        + _chunk(b"IEND", b"")
    )


def write_ico(sizes) -> bytes:
    """ICO container with one PNG-compressed entry per size (Vista+)."""
    pngs = [(size, write_png(size)) for size in sizes]
    count = len(pngs)
    header = struct.pack("<HHH", 0, 1, count)
    entries = b""
    offset = 6 + 16 * count
    for size, png_bytes in pngs:
        entries += struct.pack(
            "<BBBBHHII",
            size & 0xFF,
            size & 0xFF,
            0,
            0,
            1,
            32,
            len(png_bytes),
            offset,
        )
        offset += len(png_bytes)
    return header + entries + b"".join(png for _, png in pngs)


def main() -> None:
    ICONS_DIR.mkdir(parents=True, exist_ok=True)
    outputs = {
        "32x32.png": 32,
        "128x128.png": 128,
        "128x128@2x.png": 256,
        "icon.png": 512,
    }
    for name, size in outputs.items():
        path = ICONS_DIR / name
        path.write_bytes(write_png(size))
        print(f"wrote {path} ({path.stat().st_size} bytes)")
    ico_path = ICONS_DIR / "icon.ico"
    ico_path.write_bytes(write_ico([16, 24, 32, 48, 64, 128, 256]))
    print(f"wrote {ico_path} ({ico_path.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
