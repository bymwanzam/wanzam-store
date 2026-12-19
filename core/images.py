"""Keep uploaded pictures small, so pages load quickly on phones and slow connections.

New uploads are shrunk as they are saved (see CoreConfig.ready); `manage.py shrink_images` does the same
for pictures already uploaded. Photos without see-through parts become JPEG; pictures with transparency
(logos) stay PNG, only smaller.
"""
import io
import logging
from pathlib import PurePosixPath

from django.core.files.base import ContentFile
from PIL import Image, ImageOps, UnidentifiedImageError

log = logging.getLogger(__name__)

# (app_label, model, field): longest side in pixels.
LIMITS = {
    ("core", "sitesettings", "logo"): 400,
    ("stores", "store", "logo"): 400,
    ("catalog", "brand", "logo"): 400,
    ("catalog", "product", "image"): 1600,
    ("catalog", "productimage", "image"): 1600,
    ("core", "banner", "image"): 1920,
    ("core", "banner", "image_mobile"): 1080,
    ("parcels", "parcel", "proof_photo"): 1600,
}
SMALL_ENOUGH = 250 * 1024  # files already this small and within the size limit are left alone
JPEG_QUALITY = 82


def _has_transparency(img):
    if img.mode in ("RGBA", "LA"):
        return img.getchannel("A").getextrema()[0] < 255
    return img.mode == "P" and "transparency" in img.info


def shrink_bytes(data, max_side, name):
    """Return (new_bytes, new_name), or None if the picture is fine as it is (or isn't a picture)."""
    try:
        img = Image.open(io.BytesIO(data))
        img.load()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError):
        return None
    if (img.format or "").upper() == "GIF" and getattr(img, "is_animated", False):
        return None  # keep animations
    too_big = max(img.size) > max_side
    if not too_big and len(data) <= SMALL_ENOUGH:
        return None
    img = ImageOps.exif_transpose(img)  # phone photos: turn them the right way up before dropping EXIF
    if too_big:
        img.thumbnail((max_side, max_side), Image.LANCZOS)
    out = io.BytesIO()
    stem = PurePosixPath(name).stem
    if _has_transparency(img):
        img.convert("RGBA").save(out, "PNG", optimize=True)
        new_name = f"{stem}.png"
    else:
        img.convert("RGB").save(out, "JPEG", quality=JPEG_QUALITY, optimize=True, progressive=True)
        new_name = f"{stem}.jpg"
    if len(out.getvalue()) >= len(data) and not too_big:
        return None  # no gain
    return out.getvalue(), new_name


def shrink_upload(instance, field_name, max_side):
    """For a picture just uploaded (not yet saved to disk): swap it for a smaller copy."""
    file = getattr(instance, field_name)
    if not file or getattr(file, "_committed", True):
        return
    try:
        file.seek(0)
        data = file.read()
        file.seek(0)
        result = shrink_bytes(data, max_side, file.name)
    except Exception:  # noqa: BLE001 - never block an upload because shrinking failed
        log.exception("Could not shrink %s", file.name)
        return
    if result:
        new_data, new_name = result
        setattr(instance, field_name, ContentFile(new_data, name=new_name))


def shrink_before_save(sender, instance, **kwargs):
    meta = sender._meta
    for (app, model, field), max_side in LIMITS.items():
        if meta.app_label == app and meta.model_name == model:
            shrink_upload(instance, field, max_side)
