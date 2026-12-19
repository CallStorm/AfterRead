import os
from io import BytesIO

from PIL import Image, ImageOps

FORMATS = {"image/png": "PNG", "image/jpeg": "JPEG", "image/webp": "WEBP"}


def upload_action(state: str, same_bytes: bool) -> str:
    if not same_bytes:
        return "reject"
    return {"pending": "upload", "ready": "reuse"}.get(state, "reserve")


def max_bytes() -> int:
    return int(os.getenv("AFTERREAD_ASSET_MAX_BYTES", "16777216"))


def decode(data: bytes, media_type: str) -> Image.Image:
    """Fully validate a single still image before storing either representation."""
    limit = int(os.getenv("AFTERREAD_ASSET_MAX_PIXELS", "40000000"))
    formats = [FORMATS[media_type]]
    try:
        with Image.open(BytesIO(data), formats=formats) as image:
            if image.width * image.height > limit or getattr(image, "is_animated", False):
                raise ValueError
            image.verify()
        with Image.open(BytesIO(data), formats=formats) as image:
            image.load()
            return image.copy()
    except (OSError, SyntaxError, ValueError, Image.DecompressionBombError):
        raise ValueError("Invalid image") from None


def thumbnail(data: bytes, media_type: str) -> bytes:
    with decode(data, media_type) as image:
        image.thumbnail((480, 480))
        preview = ImageOps.exif_transpose(image).convert("RGBA")
        preview.info.clear()
        result = BytesIO()
        preview.save(result, format="WEBP")
        return result.getvalue()
