"""QR code and barcode for parcel labels, drawn as inline SVG (crisp when printed, no image files).

- QR code: the public tracking link, so anyone can scan it with a phone camera.
- Barcode (Code 128): the tracking number, for handheld scanners at hubs.
"""
import io
import re

import barcode
import segno
from barcode.writer import SVGWriter
from django.utils.safestring import mark_safe


def qr_svg(text):
    # No width/height but a viewBox, so the page's CSS decides the printed size.
    return mark_safe(segno.make(text, error="m").svg_inline(border=2, omitsize=True))


def barcode_svg(text):
    buf = io.BytesIO()
    barcode.get("code128", text, writer=SVGWriter()).write(buf, options={
        "write_text": False, "module_height": 14, "module_width": 0.33, "quiet_zone": 2,
    })
    svg = buf.getvalue().decode("utf-8")
    svg = svg[svg.index("<svg"):]  # drop the XML header and doctype so it can sit inside the page
    svg = re.sub(r"<!--.*?-->", "", svg, flags=re.S)
    return mark_safe(svg)  # printed at its own size in mm: the bar widths scanners expect
