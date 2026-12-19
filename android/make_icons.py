"""Draw the launcher icons (same look as static/img/favicon.svg) into res/mipmap-*."""
import os
import sys
from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
DENSITIES = {"mdpi": 1, "hdpi": 1.5, "xhdpi": 2, "xxhdpi": 3, "xxxhdpi": 4}
PINK, ORANGE, TEAL = (0xEC, 0x40, 0x7A), (0xFF, 0x98, 0x00), (0x00, 0xA9, 0xC0)
FONTS = ["C:/Windows/Fonts/ariblk.ttf", "C:/Windows/Fonts/seguibl.ttf", "C:/Windows/Fonts/arialbd.ttf"]


def font(size):
    for f in FONTS:
        if os.path.exists(f):
            return ImageFont.truetype(f, size)
    return ImageFont.load_default()


def gradient(size):
    img = Image.new("RGB", (size, size))
    px = img.load()
    for y in range(size):
        for x in range(size):
            t = (x + y) / (2 * (size - 1))
            px[x, y] = tuple(int(a + (b - a) * t) for a, b in zip(PINK, ORANGE))
    return img


def draw_mark(img, box_size, offset):
    """Draw the white W and teal dot inside a box_size square starting at offset."""
    d = ImageDraw.Draw(img)
    s = box_size / 64.0
    f = font(int(38 * s))
    d.text((offset + 31 * s, offset + 45 * s), "W", font=f, fill="white", anchor="ms")
    cx, cy, r, w = offset + 53 * s, offset + 53 * s, 7 * s, 3 * s
    d.ellipse([cx - r - w / 2, cy - r - w / 2, cx + r + w / 2, cy + r + w / 2], fill="white")
    d.ellipse([cx - r + w / 2, cy - r + w / 2, cx + r - w / 2, cy + r - w / 2], fill=TEAL)


def legacy_icon(px):
    big = px * 4  # supersample, then shrink for smooth edges
    img = gradient(big).convert("RGBA")
    mask = Image.new("L", (big, big), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, big - 1, big - 1], radius=big // 4, fill=255)
    draw_mark(img, big, 0)
    img.putalpha(mask)
    return img.resize((px, px), Image.LANCZOS)


def adaptive_foreground(px):
    # 108dp canvas; the visible safe zone is the centre 66dp.
    big = px * 4
    img = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    inner = int(big * 66 / 108)
    draw_mark(img, inner, (big - inner) // 2)
    return img.resize((px, px), Image.LANCZOS)


def main():
    for name, scale in DENSITIES.items():
        out = os.path.join(HERE, "res", f"mipmap-{name}")
        os.makedirs(out, exist_ok=True)
        legacy_icon(int(48 * scale)).save(os.path.join(out, "ic_launcher.png"))
        adaptive_foreground(int(108 * scale)).save(os.path.join(out, "ic_fg.png"))
    legacy_icon(512).save(os.path.join(HERE, "icon-512.png"))
    print("icons written")


if __name__ == "__main__":
    sys.exit(main())
