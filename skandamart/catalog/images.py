"""Checks and shrinks uploaded pictures before they are stored."""
from io import BytesIO
from uuid import uuid4

from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from PIL import Image, ImageOps, UnidentifiedImageError

MAX_BYTES = 8 * 1024 * 1024
MAX_SIDE = 1200
Image.MAX_IMAGE_PIXELS = 50_000_000


def prepare_image(upload):
    """Returns a small WebP file. Rebuilding the picture also drops location data and anything hidden in it."""
    if upload.size > MAX_BYTES:
        raise ValidationError('Use a picture smaller than 8 MB.')
    try:
        with Image.open(upload, formats=['JPEG', 'PNG', 'WEBP']) as picture:
            picture = ImageOps.exif_transpose(picture)
            picture = picture.convert('RGBA' if 'A' in picture.getbands() or 'transparency' in picture.info else 'RGB')
            picture.thumbnail((MAX_SIDE, MAX_SIDE))
            out = BytesIO()
            picture.save(out, 'WEBP', quality=85, method=4)
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, ValueError, SyntaxError) as error:
        raise ValidationError('This file isn’t a picture we can open. Use JPG, PNG or WebP.') from error
    return ContentFile(out.getvalue(), name=f'{uuid4().hex}.webp')
