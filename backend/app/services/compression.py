"""Shrinks uploaded study files before they are stored.

Rules that keep this safe:
  * It only ever *replaces* the upload when the result is clearly smaller; otherwise the original bytes are kept.
  * Any problem (odd file, huge image, locked PDF, library error) means "keep the original". Compression can never
    make an upload fail.
  * Text is never touched: images are resized (long side limited, still sharp enough for OCR) and PDFs are rewritten
    with better packing. Other formats (Word, PowerPoint, text, ...) are already compressed or tiny and are left alone.
"""
import io
import logging

log = logging.getLogger(__name__)

MAX_IMAGE_SIDE = 2600            # px. An A4 page photographed at this size is still about 220 dpi: fine for OCR.
MAX_IMAGE_PIXELS = 60_000_000    # refuse to decode anything bigger than this (decompression-bomb guard)
JPEG_QUALITY = 82
PDF_REWRITE_MIN_BYTES = 3 * 1024 * 1024   # only re-sample images inside PDFs that are big enough to matter
PDF_IMAGE_DPI = 160
PDF_IMAGE_QUALITY = 75
MIN_SAVING = 0.03                # not worth replacing unless at least 3% smaller


def _image(data, ext):
    from PIL import Image, ImageOps
    Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS
    img = Image.open(io.BytesIO(data))
    if img.width * img.height > MAX_IMAGE_PIXELS:
        return data
    img = ImageOps.exif_transpose(img)                       # honour the phone's rotation, then drop the tag
    if max(img.size) > MAX_IMAGE_SIDE:
        img.thumbnail((MAX_IMAGE_SIDE, MAX_IMAGE_SIDE), Image.LANCZOS)
    out = io.BytesIO()
    if ext in ("jpg", "jpeg"):
        img.convert("RGB").save(out, "JPEG", quality=JPEG_QUALITY, optimize=True, progressive=True)   # no EXIF/GPS kept
    else:
        img.save(out, "PNG", optimize=True)
    return out.getvalue()


def _pdf(data):
    import fitz  # PyMuPDF
    doc = fitz.open(stream=data, filetype="pdf")
    try:
        if doc.needs_pass or doc.is_encrypted:
            return data
        if len(data) >= PDF_REWRITE_MIN_BYTES and hasattr(doc, "rewrite_images"):
            doc.rewrite_images(dpi_threshold=PDF_IMAGE_DPI + 40, dpi_target=PDF_IMAGE_DPI, quality=PDF_IMAGE_QUALITY)
        return doc.tobytes(garbage=3, deflate=True)
    finally:
        doc.close()


def shrink_bytes(data, extension):
    """Return a clearly smaller version of the file's bytes, or None to keep the original. Never raises."""
    ext = (extension or "").lower().lstrip(".")
    if ext not in ("jpg", "jpeg", "png", "pdf") or not data:
        return None
    try:
        smaller = _pdf(data) if ext == "pdf" else _image(data, ext)
    except Exception as exc:                                  # never block an upload because of compression
        log.warning("[compression] kept the original %s (%s)", ext, exc)
        return None
    return smaller if len(smaller) <= len(data) * (1 - MIN_SAVING) else None


def shrink_bytes(data, ext):
    """The smaller version of these bytes, or None when it would not be clearly smaller (or anything goes wrong)."""
    ext = (ext or "").lower().lstrip(".")
    if ext not in ("jpg", "jpeg", "png", "pdf") or not data:
        return None
    try:
        smaller = _pdf(data) if ext == "pdf" else _image(data, ext)
    except Exception as exc:
        log.warning("[compression] kept the original %s (%s)", ext, exc)
        return None
    return smaller if len(smaller) <= len(data) * (1 - MIN_SAVING) else None


def compress_upload(file_storage, extension):
    """Replace file_storage's content with a smaller version when possible (in this process; the upload route uses
    the isolated sandbox instead when it is enabled).

    Returns {"original": bytes, "stored": bytes, "saved_percent": float, "compressed": bool}."""
    stream = file_storage.stream
    stream.seek(0)
    original = stream.read()
    stream.seek(0)
    stats = {"original": len(original), "stored": len(original), "saved_percent": 0.0, "compressed": False}
    smaller = shrink_bytes(original, extension)
    if smaller is not None:
        file_storage.stream = io.BytesIO(smaller)
        stats.update(stored=len(smaller), compressed=True, saved_percent=round(100 * (1 - len(smaller) / len(original)), 1))
    return stats
