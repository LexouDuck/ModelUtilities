"""Image fingerprints: to tell whether two image files hold the same picture (even saved differently),
or similar ones (e.g. the same texture at another resolution).

Pixels are read with Pillow if it's installed (any format), else with the PNG reader below (only the
Python standard library); other formats then only get the file's own hash.
"""
from __future__ import annotations

import hashlib
import importlib
import io
import struct
import zlib
from typing import Any, NamedTuple, Optional, Tuple

THUMB = 16                  # thumbnails: THUMB x THUMB cells
MAX_PURE_PIXELS = 4 << 20   # (the pure Python PNG reader is slow: bigger images aren't decoded)
SIMILAR = 0.04              # thumbnails differing by at most this much (on average, 0-1) are similar


class Fingerprint(NamedTuple):
    file_md5: str                       # the file's bytes
    size: Optional[Tuple[int, int]]     # (width, height)
    pixels_md5: Optional[str]           # the decoded RGBA pixels (None: couldn't decode)
    thumb: Optional[Tuple[int, ...]]    # THUMB x THUMB x RGBA averages, 0-255 (None: couldn't decode)


def fingerprint(data: bytes) -> Fingerprint:
    """An image file's fingerprint."""
    decoded = decode(data)
    if decoded is None:
        return Fingerprint(hashlib.md5(data).hexdigest(), None, None, None)
    w, h, rgba = decoded
    return Fingerprint(hashlib.md5(data).hexdigest(), (w, h), hashlib.md5(rgba).hexdigest(), thumbnail(w, h, rgba))


def same_picture(a: Fingerprint, b: Fingerprint) -> bool:
    """The same file, or the same pixels saved differently."""
    return a.file_md5 == b.file_md5 or (a.pixels_md5 is not None and a.pixels_md5 == b.pixels_md5)


def difference(a: Fingerprint, b: Fingerprint) -> float | None:
    """How different two pictures look (0: the same, 1: opposite), from their thumbnails; None if
    unknown, or if their proportions differ (then they aren't the same texture)."""
    if a.thumb is None or b.thumb is None or a.size is None or b.size is None:
        return None
    ra, rb = a.size[0] / a.size[1], b.size[0] / b.size[1]
    if abs(ra - rb) > 0.1 * max(ra, rb):
        return None
    return sum(abs(x - y) for x, y in zip(a.thumb, b.thumb)) / (255.0 * len(a.thumb))


def similar(a: Fingerprint, b: Fingerprint) -> bool:
    d = difference(a, b)
    return d is not None and d <= SIMILAR


def thumbnail(w: int, h: int, rgba: bytes) -> tuple[int, ...]:
    """THUMB x THUMB cells of RGBA averages, from up to 4 x 4 samples per cell."""
    out: list[int] = []
    n = 4
    for cy in range(THUMB):
        for cx in range(THUMB):
            sums = [0, 0, 0, 0]
            for sy in range(n):
                y = min(h - 1, (cy * n + sy) * h // (THUMB * n))
                for sx in range(n):
                    x = min(w - 1, (cx * n + sx) * w // (THUMB * n))
                    i = (y * w + x) * 4
                    for c in range(4):
                        sums[c] += rgba[i + c]
            out += [s // (n * n) for s in sums]
    return tuple(out)


def decode(data: bytes) -> tuple[int, int, bytes] | None:
    """(width, height, RGBA pixels, 8 bits each, top row first), or None if it can't be read."""
    try:
        Image: Any = importlib.import_module("PIL.Image")   # (optional)
    except ImportError:
        return decode_png(data)
    try:
        with Image.open(io.BytesIO(data)) as im:
            im = im.convert("RGBA")
            return im.width, im.height, im.tobytes()
    except Exception:  # (Pillow can't read it: try without)
        return decode_png(data)


def decode_png(data: bytes) -> tuple[int, int, bytes] | None:
    """A PNG's pixels as RGBA (8 bits each), with the standard library only. None if it isn't a PNG,
    is interlaced, damaged, or too big to decode quickly."""
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    pos, idat = 8, []
    w = h = depth = ctype = interlace = 0
    palette, trns = b"", b""
    while pos + 8 <= len(data):
        length, kind = struct.unpack(">I4s", data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + length]
        pos += 12 + length
        if kind == b"IHDR":
            w, h, depth, ctype, _comp, _filt, interlace = struct.unpack(">IIBBBBB", body[:13])
        elif kind == b"PLTE":
            palette = body
        elif kind == b"tRNS":
            trns = body
        elif kind == b"IDAT":
            idat.append(body)
        elif kind == b"IEND":
            break
    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}.get(ctype)
    if not w or not h or channels is None or interlace or w * h > MAX_PURE_PIXELS:
        return None
    if depth not in (8, 16) and not (depth in (1, 2, 4) and ctype in (0, 3)):
        return None
    try:
        raw = zlib.decompress(b"".join(idat))
    except zlib.error:
        return None
    bpp = max(1, channels * depth // 8)            # bytes per pixel, for the filters
    stride = (w * channels * depth + 7) // 8       # bytes per row
    if len(raw) < h * (stride + 1):
        return None
    rows = _unfilter(raw, h, stride, bpp)
    return w, h, _to_rgba(rows, w, h, depth, ctype, palette, trns)


def _unfilter(raw: bytes, h: int, stride: int, bpp: int) -> bytearray:
    """PNG's scanlines without their filters."""
    out = bytearray(h * stride)
    prev = bytearray(stride)
    for y in range(h):
        start = y * (stride + 1)
        kind = raw[start]
        line = bytearray(raw[start + 1:start + 1 + stride])
        if kind == 1:      # Sub
            for i in range(bpp, stride):
                line[i] = (line[i] + line[i - bpp]) & 255
        elif kind == 2:    # Up
            line = bytearray((a + b) & 255 for a, b in zip(line, prev))
        elif kind == 3:    # Average
            for i in range(stride):
                left = line[i - bpp] if i >= bpp else 0
                line[i] = (line[i] + ((left + prev[i]) >> 1)) & 255
        elif kind == 4:    # Paeth
            for i in range(stride):
                a = line[i - bpp] if i >= bpp else 0
                b = prev[i]
                c = prev[i - bpp] if i >= bpp else 0
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                line[i] = (line[i] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 255
        out[y * stride:(y + 1) * stride] = line
        prev = line
    return out


def _to_rgba(rows: bytearray, w: int, h: int, depth: int, ctype: int, palette: bytes, trns: bytes) -> bytes:
    stride = len(rows) // h
    if depth == 16:   # (the high bytes)
        rows = rows[::2]
        stride //= 2
        depth = 8
    if depth < 8:     # 1, 2, 4 bits: one value per pixel
        per_byte, mask = 8 // depth, (1 << depth) - 1
        values = bytearray()
        for y in range(h):
            line = rows[y * stride:(y + 1) * stride]
            values += bytes((line[x // per_byte] >> (8 - depth * (x % per_byte + 1))) & mask for x in range(w))
        if ctype == 0:   # gray: scale to 0-255
            values = bytearray(v * 255 // mask for v in values)
        rows = values
    if ctype == 6:
        return bytes(rows)
    out = bytearray(w * h * 4)
    if ctype == 2:
        out[0::4], out[1::4], out[2::4] = rows[0::3], rows[1::3], rows[2::3]
        out[3::4] = b"\xff" * (w * h)
        if len(trns) >= 6:   # (one transparent colour)
            key = bytes(trns[1::2][:3])
            for i in range(w * h):
                if rows[i * 3:i * 3 + 3] == key:
                    out[i * 4 + 3] = 0
    elif ctype == 0:
        out[0::4] = out[1::4] = out[2::4] = rows
        out[3::4] = b"\xff" * (w * h)
    elif ctype == 4:
        out[0::4] = out[1::4] = out[2::4] = rows[0::2]
        out[3::4] = rows[1::2]
    elif ctype == 3:
        colors = [bytes(palette[i * 3:i * 3 + 3]) + bytes([trns[i] if i < len(trns) else 255])
                  for i in range(len(palette) // 3)] + [b"\0\0\0\xff"] * 256
        out = bytearray(b"".join(colors[v] for v in rows))
    return bytes(out)
