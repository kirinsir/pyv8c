"""Canvas encoding implementation."""

import math
import struct
import zlib

from pyv8c import pyv8
from ....foundation.arguments import MISSING, dom_string
from .bitmap import bitmap_source_image, raster_size_supported


def _png_chunk(kind, data):
    """One PNG chunk, including the CRC of its type and data."""
    return (struct.pack('>I', len(data)) + kind + data
            + struct.pack('>I', zlib.crc32(kind + data)))


def _idat_chunks(parts):
    """Cut each zlib piece on Chromium's 4096-byte IDAT buffer.

    A full buffer ends one chunk. Each piece also ends its chunk, which is the
    sync-flush boundary and the final finish tail.
    """
    chunks = []
    pending = bytearray()
    for part in parts:
        data = memoryview(part)
        offset = 0
        while offset < len(data):
            room = 4096 - len(pending)
            take = min(room, len(data) - offset)
            pending.extend(data[offset:offset + take])
            offset += take
            if len(pending) == 4096:
                chunks.append(_png_chunk(b'IDAT', pending))
                pending = bytearray()
        if pending:
            chunks.append(_png_chunk(b'IDAT', pending))
            pending = bytearray()
    return b''.join(chunks)


def _canvas_png(width, height, pixels):
    """Encode RGBA rows with PNG's Up filter and Chromium's low compression.

    Filtered rows go through miniz level 1. The stream is sync-flushed, then
    finished, and each of those pieces is split into 4096-byte IDAT chunks.
    """
    row_size = width * 4
    filtered = bytearray()
    previous = bytes(row_size)
    for offset in range(0, len(pixels), row_size):
        row = pixels[offset:offset + row_size]
        filtered.append(2)
        filtered.extend((value - above) & 255 for value, above in zip(row, previous))
        previous = row
    from pyv8c._native._native import zlib_level1
    sync, tail = zlib_level1(bytes(filtered))
    header = struct.pack('>IIBBBBB', width, height, 8, 6, 0, 0, 0)
    return (b'\x89PNG\r\n\x1a\n' + _png_chunk(b'IHDR', header)
            + _idat_chunks((sync, tail))
            + _png_chunk(b'IEND', b''))


def normalize_encoding_type(kind):
    if kind is MISSING or kind is pyv8.Undefined:
        return 'image/png'
    requested = dom_string(kind).lower()
    return requested if requested in ('image/png', 'image/jpeg', 'image/webp') else 'image/png'


def normalize_encoding_quality(value):
    # The IDL argument is `any`: Chrome considers only primitive JS numbers.
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        value = float(value)
        if math.isfinite(value) and 0 <= value <= 1:
            return value
    return None


def encode_canvas(canvas, kind, quality):
    """Encode the current surface without acquiring or changing its context.

    PNG stays on the 4096-byte IDAT encoder. JPEG and WebP use the Skia surface.
    """
    if not raster_size_supported(canvas._width, canvas._height):
        return kind, None
    try:
        image = bitmap_source_image(canvas)
        if image is None:
            return kind, None
        if kind == 'image/png':
            width, height = image.size
            return kind, _canvas_png(width, height, image.read(0, 0, width, height))
        return kind, image.encode(kind, quality)
    except ValueError:
        return kind, None
