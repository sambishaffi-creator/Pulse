"""Runs INSIDE the isolated child process started by app/services/sandbox.py. Never import this from the web app.

It is the only place that opens an uploaded file with a parser (MuPDF, pypdf, python-docx, Pillow, antiword, Tesseract ...).
It never runs anything found in a file: it only looks at it, decides whether it is acceptable, and reads text out of it.

Usage:  python -m app.services.sandbox_worker <command> <input path> <result file> [<compressed output file>]
  screen     decide if the file is acceptable (no active content), and shrink it if that helps
  text       extract the readable text
  structure  extract headings/tables
The answer is written as JSON to <result file>, so stray library output on stdout can never confuse the caller.
"""
import json
import os
import re
import sys
import zipfile

MAX_PDF_PAGES = 800
MAX_PDF_OBJECTS = 300_000
MAX_IMAGE_PIXELS = 60_000_000
MAX_TEXT_CHARS = 8_000_000

# --- PDF: things a PDF can contain that do something rather than just show something -------------------------
# Matched against the full source text of every object, so actions nested inside other objects are found too, and after
# decoding "#xx" name escapes (attackers write /J#61vaScript to hide the word from simple scanners).
PDF_ACTIVE = re.compile(r"/(JS|JavaScript|Launch|RichMedia|EmbeddedFile|EmbeddedFiles|XFA|SubmitForm|ImportData|GoToE|Rendition|Movie|Sound)(?![A-Za-z0-9])")
PDF_NAME_ESCAPE = re.compile(r"#([0-9A-Fa-f]{2})")


def _unescape_names(text):
    return PDF_NAME_ESCAPE.sub(lambda m: chr(int(m.group(1), 16)), text)


# --- packaged documents (docx, pptx, xlsx, odt, ods, epub) ----------------------------------------------------
ZIP_BAD_SUFFIXES = (".exe", ".dll", ".com", ".bat", ".cmd", ".ps1", ".vbs", ".vbe", ".js", ".jse", ".wsf", ".scr", ".jar", ".msi",
                    ".sh", ".so", ".class", ".lnk", ".hta", ".bin")
ZIP_BAD_FRAGMENTS = ("vbaproject", "/embeddings/", "/activex/", "/macros/", "vbadata.xml")
ZIP_BAD_PREFIXES = ("basic/", "scripts/", "embeddings/", "activex/", "macros/")

TEXT_LIKE = {"txt", "md", "markdown", "csv", "html", "htm"}
OLE_MARKERS = (b"_VBA_PROJECT", "VBA".encode("utf-16le"), "Macros".encode("utf-16le"), "ObjectPool".encode("utf-16le"))
RTF_MARKERS = (b"\\objdata", b"\\objemb", b"\\objlink", b"\\objautlink", b"\\objupdate", b"\\template")


def _reject(message):
    return {"ok": False, "reason": message}


def _has_active_content(sources):
    return any(PDF_ACTIVE.search(_unescape_names(src or "")) for src in sources)


def _active_pdf():
    return _reject("This PDF contains scripts or embedded programs, which StudyPulse does not accept. "
                   "Open it and use Print > Save as PDF to make a clean copy, then upload that.")


def _inspect_pdf(path):
    import fitz
    doc = fitz.open(path)
    try:
        if doc.needs_pass or doc.is_encrypted:
            return _reject("Password-protected PDFs cannot be read. Remove the password and upload it again.")
        if doc.page_count > MAX_PDF_PAGES:
            return _reject(f"This PDF has too many pages ({doc.page_count}). Please split it into smaller files.")
        count = doc.xref_length()
        if count > MAX_PDF_OBJECTS:
            return _reject("This PDF is too complex to process safely.")
        if doc.embfile_count():
            return _reject("This PDF has other files attached inside it, which StudyPulse does not accept.")
        sources = [doc.pdf_trailer()]
        for xref in range(1, count):
            try:
                sources.append(doc.xref_object(xref, compressed=True))
            except Exception:
                continue                                        # an unreadable object is not "active"; extraction will cope
            if len(sources) >= 512:                             # check in batches so memory stays small
                if _has_active_content(sources):
                    return _active_pdf()
                sources = []
        if _has_active_content(sources):
            return _active_pdf()
        return {"ok": True, "pages": doc.page_count}
    finally:
        doc.close()


def _inspect_zip_package(path):
    try:
        with zipfile.ZipFile(path) as zf:
            for info in zf.infolist():
                name = info.filename.replace("\\", "/")
                low = name.lower()
                if info.flag_bits & 0x1:
                    return _reject("Encrypted documents cannot be read. Remove the password and upload it again.")
                if low.startswith("/") or ".." in low.split("/"):
                    return _reject("This document has an unsafe internal structure.")
                if low.endswith(ZIP_BAD_SUFFIXES) or any(f in low for f in ZIP_BAD_FRAGMENTS) or low.startswith(ZIP_BAD_PREFIXES):
                    return _reject("This document contains macros, scripts or embedded programs, which StudyPulse does not accept. "
                                   "Save a clean copy (for Word: File > Save As > .docx without macros) and upload that.")
    except (zipfile.BadZipFile, OSError, ValueError, RuntimeError):
        return _reject("This document is corrupt or not a valid file.")
    return {"ok": True}


def _read_head(path, limit=20_000_000):
    with open(path, "rb") as f:
        return f.read(limit)


def _inspect_legacy_office(path):
    data = _read_head(path)
    if any(marker in data for marker in OLE_MARKERS):
        return _reject("This older Office file contains macros or embedded objects, which StudyPulse does not accept. "
                       "Save it as .docx / .pptx / .xlsx without macros and upload that.")
    return {"ok": True}


def _inspect_rtf(path):
    data = _read_head(path, 20_000_000).lower()
    if any(marker in data for marker in RTF_MARKERS):
        return _reject("This RTF file contains embedded objects, which StudyPulse does not accept. Save it as .docx or plain text.")
    return {"ok": True}


def _inspect_text_like(path):
    head = _read_head(path, 65536)
    if b"\x00" in head:
        return _reject("This file does not look like a text document.")
    odd = sum(1 for b in head if b < 9 or 14 <= b <= 31 and b != 27)
    if head and odd / len(head) > 0.02:
        return _reject("This file does not look like a text document.")
    return {"ok": True}


def _inspect_image(path, ext):
    from PIL import Image
    Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS
    try:
        with Image.open(path) as img:
            expected = "JPEG" if ext in ("jpg", "jpeg") else "PNG"
            if img.format != expected:
                return _reject("This image does not match its file type.")
            if img.width * img.height > MAX_IMAGE_PIXELS:
                return _reject("This image is too large. Please upload a smaller photo.")
            img.verify()
    except Exception:
        return _reject("This image is damaged or not a valid picture.")
    return {"ok": True}


def inspect(path, ext):
    """Look inside the file. Returns {"ok": True} or {"ok": False, "reason": <message for the student>}."""
    ext = ext.lower().lstrip(".")
    if ext == "pdf":
        return _inspect_pdf(path)
    if ext in ("docx", "pptx", "xlsx", "odt", "ods", "epub"):
        return _inspect_zip_package(path)
    if ext in ("doc", "ppt", "xls"):
        return _inspect_legacy_office(path)
    if ext == "rtf":
        return _inspect_rtf(path)
    if ext in ("jpg", "jpeg", "png"):
        return _inspect_image(path, ext)
    if ext in TEXT_LIKE:
        return _inspect_text_like(path)
    return {"ok": True}


def _jsonable(value):
    if isinstance(value, (set, frozenset)):
        return sorted(_jsonable(v) for v in value)
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    return value


def main(argv):
    command, path, result_file = argv[1], argv[2], argv[3]
    ext = os.path.splitext(path)[1].lower().lstrip(".")
    if command == "screen":
        verdict = inspect(path, ext)
        if verdict.get("ok") and len(argv) > 4:
            from app.services import compression
            with open(path, "rb") as f:
                data = f.read()
            smaller = compression.shrink_bytes(data, ext)
            if smaller is not None:
                with open(argv[4], "wb") as out:
                    out.write(smaller)
                verdict["compressed"] = True
        out = verdict
    elif command == "text":
        from app.services.pdf_service import extract_document_text
        out = {"text": (extract_document_text(path) or "")[:MAX_TEXT_CHARS]}
    elif command == "structure":
        from app.services.pdf_service import extract_structure
        out = {"structure": _jsonable(extract_structure(path))}
    else:
        out = {"error": "unknown command"}
    with open(result_file, "w", encoding="utf-8") as f:
        json.dump(out, f)


if __name__ == "__main__":
    main(sys.argv)
