"""
Profile avatar upload service.

Accepts an uploaded image, validates it is a genuine image (not just a
file renamed to .jpg), then normalises it into a square, WhatsApp-style
thumbnail: centre-cropped to a square and resized to a fixed pixel size, so
avatars display consistently everywhere in the UI regardless of the
original photo's aspect ratio. Old avatar files are cleaned up when a user
replaces their photo, so orphaned uploads don't accumulate on disk.
"""
import os
import uuid
from PIL import Image, UnidentifiedImageError

ALLOWED_CONTENT_SNIFF = {"JPEG", "PNG", "WEBP"}


class InvalidImageError(Exception):
    pass


def _center_crop_to_square(img: Image.Image) -> Image.Image:
    width, height = img.size
    side = min(width, height)
    left = (width - side) // 2
    top = (height - side) // 2
    return img.crop((left, top, left + side, top + side))


def save_avatar(file_storage, avatar_folder: str, size_px: int, old_filename: str = None) -> str:
    """
    Validates and saves the uploaded avatar. Returns the new filename
    (not a full path) to store on the user record. Raises InvalidImageError
    with a user-facing message if the upload isn't a usable image.
    """
    os.makedirs(avatar_folder, exist_ok=True)

    try:
        img = Image.open(file_storage.stream)
        img.verify()  # confirms it's a genuine, non-corrupt image
        # verify() consumes the file object, so re-open to actually process it
        file_storage.stream.seek(0)
        img = Image.open(file_storage.stream)
        img_format = (img.format or "").upper()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError):
        raise InvalidImageError("This file doesn't look like a valid image. Please upload a JPG, PNG, or WebP file.")

    if img_format not in ALLOWED_CONTENT_SNIFF:
        raise InvalidImageError("Only JPG, PNG, or WebP images are supported.")

    img = img.convert("RGB")
    img = _center_crop_to_square(img)
    img = img.resize((size_px, size_px), Image.LANCZOS)

    new_filename = f"{uuid.uuid4().hex}.jpg"
    new_path = os.path.join(avatar_folder, new_filename)
    img.save(new_path, format="JPEG", quality=88)

    if old_filename:
        old_path = os.path.join(avatar_folder, old_filename)
        if os.path.exists(old_path):
            try:
                os.remove(old_path)
            except OSError:
                pass

    return new_filename


def delete_avatar(avatar_folder: str, filename: str):
    if not filename:
        return
    path = os.path.join(avatar_folder, filename)
    if os.path.exists(path):
        try:
            os.remove(path)
        except OSError:
            pass
