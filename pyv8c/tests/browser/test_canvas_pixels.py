"""Opaque canvas pixels when Pillow is absent, and the same reads when it is present."""

import base64
import hashlib
import json
import struct

from pyv8c.async_api import Browser
from pyv8c.web.graphics.canvas.encoding import _canvas_png

# Chromium's low-compression PNG for a transparent 1x1 surface.
_TINY_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR4AWJiYGBgAAAAAP//"
    "XRcpzQAAAAZJREFUAwAADwADJDd96QAAAABJRU5ErkJggg=="
)
# 2x2 red, green, blue, white. Level-1 Up filter, sync flush, then the finish tail.
_SQUARE_PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d494844520000000200000002080600000072b60d24"
    "0000001649444154780162facfc0f01f0499184124c37f0600000000ffffe3ee657a"
    "00000006494441540300410f06ffe5ce5b000000000049454e44ae426082"
)


def _idat_lengths(png):
    offset = 8
    lengths = []
    while offset + 12 <= len(png):
        length = struct.unpack_from(">I", png, offset)[0]
        kind = png[offset + 4:offset + 8]
        if kind == b"IDAT":
            lengths.append(length)
        offset += 12 + length
        if kind == b"IEND":
            break
    return lengths


def _xorshift_pixels(width, height):
    state = 0x12345678
    pixels = bytearray(width * height * 4)
    for index in range(len(pixels)):
        state = (state * 1664525 + 1013904223) & 0xFFFFFFFF
        pixels[index] = state >> 24
    return bytes(pixels)


def test_low_compression_png_matches_chromium_bytes():
    assert _canvas_png(1, 1, bytes(4)) == _TINY_PNG
    square = bytes([
        255, 0, 0, 255, 0, 255, 0, 255,
        0, 0, 255, 255, 255, 255, 255, 255,
    ])
    assert _canvas_png(2, 2, square) == _SQUARE_PNG
    wide = _canvas_png(160, 40, _xorshift_pixels(160, 40))
    assert len(wide) == 25799
    assert hashlib.sha256(wide).hexdigest() == (
        "13b10a8935737cfe4b0fc136ad09b90bb937bed2e34ef233cda45209533a45da"
    )
    assert _idat_lengths(wide) == [4096, 4096, 4096, 4096, 4096, 4096, 1076, 6]


async def test_opaque_rect_round_trips_through_png_and_image_data():
    browser = (await Browser(real_network=False, stub_logging="off").__aenter__())
    try:
        page = browser.new_profile().new_page()
        (await page.set_content("<body></body>", url="https://canvas.test/", wait_until="commit"))
        page.evaluate("""(() => {
          const canvas = document.createElement('canvas');
          canvas.width = 4;
          canvas.height = 3;
          const context = canvas.getContext('2d');
          context.fillStyle = 'rgba(255,255,255,1)';
          context.fillRect(0, 0, 1, 1);
          const direct = Array.from(context.getImageData(0, 0, 1, 1).data);
          const neighbor = Array.from(context.getImageData(1, 0, 1, 1).data);
          const url = canvas.toDataURL();
          const image = new Image();
          image.onload = () => {
            const next = document.createElement('canvas');
            next.width = 4;
            next.height = 3;
            const drawn = next.getContext('2d');
            drawn.drawImage(image, 0, 0);
            const round = Array.from(drawn.getImageData(0, 0, 1, 1).data);
            context.clearRect(0, 0, 1, 1);
            const cleared = Array.from(context.getImageData(0, 0, 1, 1).data);
            const data = context.createImageData(1, 1);
            data.data[0] = 0;
            data.data[1] = 0;
            data.data[2] = 255;
            data.data[3] = 255;
            context.putImageData(data, 2, 1);
            const put = Array.from(context.getImageData(2, 1, 1, 1).data);
            window.__round = {direct, neighbor, round, cleared, put};
          };
          image.onerror = () => { window.__round = {error: 'load'}; };
          image.src = url;
        })()""")
        (await page.wait_for("window.__round !== undefined", timeout=5))
        result = json.loads(page.evaluate("JSON.stringify(window.__round)"))
    finally:
        (await browser.close())
    assert result == {
        "direct": [255, 255, 255, 255],
        "neighbor": [0, 0, 0, 0],
        "round": [255, 255, 255, 255],
        "cleared": [0, 0, 0, 0],
        "put": [0, 0, 255, 255],
    }
