import io
import secrets
from pathlib import Path

from fastapi import HTTPException, UploadFile
from PIL import Image, ImageOps, UnidentifiedImageError

from ..config import get_settings

MAX_BYTES = 2 * 1024 * 1024
Image.MAX_IMAGE_PIXELS = 25_000_000


def process(data: bytes) -> bytes:
    """Decode by content (not filename), then re-encode pixels only so no metadata survives."""
    try:
        with Image.open(io.BytesIO(data), formats=["JPEG", "PNG", "WEBP"]) as img:
            if img.width * img.height > Image.MAX_IMAGE_PIXELS:
                raise HTTPException(400, "Image dimensions are too large.")
            img = ImageOps.exif_transpose(img)
            img = ImageOps.fit(img.convert("RGB"), (256, 256))
            clean = Image.new("RGB", img.size)
            clean.paste(img)
            out = io.BytesIO()
            clean.save(out, "WEBP", quality=85)
            return out.getvalue()
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        raise HTTPException(400, "Upload a JPG, PNG or WebP image.")


async def save(upload: UploadFile) -> str:
    data = await upload.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise HTTPException(413, "Profile picture must be 2 MB or smaller.")
    out = process(data)
    name = secrets.token_hex(16) + ".webp"
    folder = Path(get_settings().avatar_dir)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_bytes(out)
    return name
