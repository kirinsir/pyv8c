"""Skia draws canvas text onto the pixel buffer. PNG bytes stay on the old encoder."""

import base64
import hashlib

from pyv8c.async_api import Browser
from pyv8c.web.graphics.canvas.encoding import _canvas_png

# BrowserLeaks hashes this data URL. Two colors and this digest are the empty-text image.
_ANDROID_SIGNATURE = "ab1842fe0d6b328cc41dcdd62d4a0a96"
_DRAW = """
(() => {
  const canvas = document.createElement('canvas');
  canvas.width = 220;
  canvas.height = 30;
  const ctx = canvas.getContext('2d');
  const txt = "BrowserLeaks,com <canvas> 1.0";
  ctx.textBaseline = "top";
  ctx.font = "14px 'Arial'";
  ctx.textBaseline = "alphabetic";
  ctx.fillStyle = "#f60";
  ctx.fillRect(125, 1, 62, 20);
  ctx.fillStyle = "#069";
  ctx.fillText(txt, 2, 15);
  ctx.fillStyle = "rgba(102, 204, 0, 0.7)";
  ctx.fillText(txt, 4, 17);
  return [canvas.toDataURL(), Array.from(ctx.getImageData(0, 0, 220, 30).data)];
})()
"""


async def test_browserleaks_text_leaves_the_two_color_signature():
    from pyv8c._native import RasterCanvas
    assert RasterCanvas is not None
    browser = (await Browser(real_network=False, stub_logging="off").__aenter__())
    try:
        page = browser.new_profile().new_page()
        (await page.set_content("<body></body>", url="https://canvas.test/", wait_until="commit"))
        url, samples = page.evaluate(_DRAW)
    finally:
        (await browser.close())
    pixels = bytes(samples)
    colors = {pixels[offset:offset + 4] for offset in range(0, len(pixels), 4)}
    body = base64.b64decode(url.split(",", 1)[1])
    assert len(colors) > 2
    assert hashlib.md5(url.encode()).hexdigest() != _ANDROID_SIGNATURE
    assert body == _canvas_png(220, 30, pixels)
    assert len(body) > 363
