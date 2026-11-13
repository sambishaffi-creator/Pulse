"""
PDF Upload and Text Extraction service (FR-PDF-01..07).

Three-tier extraction fallback chain:
    1. pdfplumber (primary)  - best layout-aware text extraction.
    2. pypdf (fallback)      - used per-page whenever pdfplumber can't parse
                               a given page, exactly as specified in the SDS
                               (Part I Section 3.6 / Part II Section 4.3).
    3. pdfminer.six (fallback of the fallback) - a third, lower-level
       extractor tried only when BOTH of the above return nothing usable
       for a page. pdfminer.six is more permissive about malformed PDF
       structure than either of the other two libraries, so it occasionally
       recovers text from a file that trips up both pdfplumber and pypdf
       (e.g. certain PDFs produced by older or non-standard PDF writers).
       This was added specifically so a single "unlucky" file format quirk
       doesn't produce a "Failed" upload when a third, more forgiving
       parser could have handled it.

Also extracts two structural signals pdfplumber exposes but plain-text
extraction throws away, both feeding into the fuzzy question-quality
scorer (question_engine.py):
    - Bold/emphasised terms: notes almost always bold the term they are
      defining, so a term that appears bolded in the source PDF is a
      strong, genuinely-structural signal (not a guess) that it deserves
      extra weight when ranking candidate questions.
    - Tables: pdfplumber can extract real tabular data. A table row is
      essentially a pre-packaged fact ("<row label> -> <cell value>"),
      which the question engine turns directly into recall questions
      without needing any sentence-pattern matching at all.
"""
import os
import uuid
import logging
import re
import pdfplumber
from pypdf import PdfReader

logger = logging.getLogger(__name__)


def _ocr_image(path: str) -> str:
    """OCR one image when optional OCR dependencies are available."""
    if os.environ.get("OCR_ENABLED", "true").lower() not in {"1", "true", "yes", "on"}:
        return ""
    try:
        from PIL import Image, ImageOps
        import pytesseract
        Image.MAX_IMAGE_PIXELS = 20_000_000
        image = Image.open(path).convert("L")
        image = ImageOps.autocontrast(image)
        return (pytesseract.image_to_string(image, lang=os.environ.get("OCR_LANGUAGE", "eng")) or "").strip()
    except Exception as exc:
        logger.warning("[pdf_service] image OCR unavailable/failed for %s: %s", path, exc)
        return ""


def _ocr_pdf(path: str) -> str:
    """OCR scanned PDF pages using PyMuPDF + Tesseract with a hard page bound."""
    if os.environ.get("OCR_ENABLED", "true").lower() not in {"1", "true", "yes", "on"}:
        return ""
    try:
        import fitz
        from PIL import Image, ImageOps
        import pytesseract
        max_pages = max(1, int(os.environ.get("OCR_MAX_PAGES", "25")))
        lang = os.environ.get("OCR_LANGUAGE", "eng")
        doc = fitz.open(path)
        chunks = []
        try:
            for index, page in enumerate(doc):
                if index >= max_pages:
                    break
                pix = page.get_pixmap(matrix=fitz.Matrix(3.0, 3.0), alpha=False)
                image = Image.frombytes("RGB", [pix.width, pix.height], pix.samples).convert("L")
                image = ImageOps.autocontrast(image)
                text = (pytesseract.image_to_string(image, lang=lang) or "").strip()
                if text:
                    chunks.append(f"[OCR page {index + 1}]\n{text}")
        finally:
            doc.close()
        return "\n\n".join(chunks).strip()
    except Exception as exc:
        logger.warning("[pdf_service] scanned-PDF OCR unavailable/failed for %s: %s", path, exc)
        return ""


def save_upload(file_storage, upload_folder: str) -> str:
    os.makedirs(upload_folder, exist_ok=True)
    ext = os.path.splitext(file_storage.filename)[1].lower()
    safe_name = f"{uuid.uuid4().hex}{ext}"
    path = os.path.join(upload_folder, safe_name)
    file_storage.save(path)
    return path


def extract_text(pdf_path: str) -> str:
    text_parts = []
    try:
        with pdfplumber.open(pdf_path) as pdf:
            for i, page in enumerate(pdf.pages):
                page_text = None
                try:
                    page_text = page.extract_text()
                except Exception:
                    page_text = None
                if not page_text or not page_text.strip():
                    page_text = _pypdf_fallback_page(pdf_path, i)
                if not page_text or not page_text.strip():
                    page_text = _pdfminer_fallback_page(pdf_path, i)
                if page_text:
                    text_parts.append(page_text)
    except Exception as exc:
        logger.warning("[pdf_service] pdfplumber failed to open %s (%s) - falling back to pypdf.", pdf_path, exc)
        text = _pypdf_fallback_full(pdf_path)
        if not text.strip():
            logger.warning("[pdf_service] pypdf also produced nothing for %s - falling back to pdfminer.six.", pdf_path)
            text = _pdfminer_fallback_full(pdf_path)
        return text

    return "\n".join(text_parts).strip()


def _pypdf_fallback_page(pdf_path: str, page_index: int) -> str:
    try:
        reader = PdfReader(pdf_path)
        if page_index < len(reader.pages):
            return reader.pages[page_index].extract_text() or ""
    except Exception:
        pass
    return ""


def _pypdf_fallback_full(pdf_path: str) -> str:
    try:
        reader = PdfReader(pdf_path)
        return "\n".join((p.extract_text() or "") for p in reader.pages).strip()
    except Exception:
        return ""


def _pdfminer_fallback_page(pdf_path: str, page_index: int) -> str:
    try:
        from pdfminer.high_level import extract_text as pdfminer_extract_text
        # pdfminer.six extracts a whole document at once rather than one
        # page at a time by default; page_numbers lets us scope it to just
        # the page that both other extractors failed on, so this stays a
        # true per-page fallback rather than re-extracting the whole file.
        return pdfminer_extract_text(pdf_path, page_numbers=[page_index]) or ""
    except Exception as exc:
        logger.warning("[pdf_service] pdfminer.six fallback failed for page %d of %s: %s", page_index, pdf_path, exc)
        return ""


def _pdfminer_fallback_full(pdf_path: str) -> str:
    try:
        from pdfminer.high_level import extract_text as pdfminer_extract_text
        return (pdfminer_extract_text(pdf_path) or "").strip()
    except Exception as exc:
        logger.warning("[pdf_service] pdfminer.six full-document fallback failed for %s: %s", pdf_path, exc)
        return ""


def has_extractable_text(text: str) -> bool:
    return bool(text and len(text.strip()) >= 20)


# ---------------------------------------------------------------------------
# Structural signal extraction (bold terms + tables)
# ---------------------------------------------------------------------------

def extract_structure(path: str, max_tables: int = 30) -> dict:
    """Extract structural evidence for the question engine across formats.

    Returns bold/emphasised terms, table rows and heading-like sections. PDF
    gets the richest page-aware extraction; Office/OpenDocument/spreadsheet
    formats receive format-specific structural handling where practical.
    """
    ext = os.path.splitext(path)[1].lower()
    if ext == ".pdf":
        return _extract_pdf_structure(path, max_tables=max_tables)
    try:
        if ext == ".docx": return _extract_docx_structure(path, max_tables)
        if ext == ".pptx": return _extract_pptx_structure(path, max_tables)
        if ext in {".xlsx", ".xls", ".ods"}: return _extract_spreadsheet_structure(path, ext, max_tables)
        if ext == ".odt": return _extract_odt_structure(path, max_tables)
        if ext in {".md", ".markdown", ".html", ".htm"}: return _extract_text_headings_structure(path)
    except Exception as exc:
        logger.warning("[pdf_service] structural extraction failed for %s: %s", path, exc)
    return {"bold_terms": set(), "tables": [], "headings": []}


def _extract_pdf_structure(pdf_path: str, max_tables: int = 30) -> dict:
    bold_terms = set(); tables = []; headings = []; cumulative_offset = 0
    try:
        with pdfplumber.open(pdf_path) as pdf:
            for page_number, page in enumerate(pdf.pages, start=1):
                bold_terms |= _extract_bold_terms(page)
                try:
                    page_text = page.extract_text() or ""
                    for h in detect_heading_sections(page_text, page_number=page_number):
                        h["start_offset"] += cumulative_offset; h["heading_offset"] += cumulative_offset
                        headings.append(h)
                    cumulative_offset += len(page_text) + 1
                except Exception:
                    pass
                if len(tables) < max_tables:
                    try:
                        for table in page.extract_tables() or []:
                            if table and len(table) >= 2:
                                tables.append(table)
                                if len(tables) >= max_tables: break
                    except Exception as exc:
                        logger.debug("[pdf_service] table extraction failed: %s", exc)
    except Exception as exc:
        logger.warning("[pdf_service] PDF structural extraction failed for %s: %s", pdf_path, exc)
    for idx, heading in enumerate(headings):
        heading["end_offset"] = headings[idx + 1]["heading_offset"] if idx + 1 < len(headings) else cumulative_offset
    return {"bold_terms": bold_terms, "tables": tables, "headings": headings}


def _extract_docx_structure(path, max_tables):
    from docx import Document
    doc=Document(path); headings=[]; bold=set(); tables=[]; offset=0
    for p in doc.paragraphs:
        txt=p.text.strip()
        if not txt: offset += len(p.text)+1; continue
        if p.style and str(p.style.name).lower().startswith(("heading", "title", "subtitle")):
            headings.append({"title":txt[:120],"start_offset":offset+len(p.text)+1,"heading_offset":offset,"page_number":None})
        if any(run.bold for run in p.runs):
            for run in p.runs:
                if run.bold and 3 <= len(run.text.strip()) <= 40 and run.text.strip().replace(" ","").isalnum():
                    bold.add(run.text.strip())
        offset += len(p.text)+1
    for table in doc.tables[:max_tables]:
        rows=[]
        for row in table.rows:
            vals=[c.text.strip() for c in row.cells]
            if any(vals): rows.append(vals)
        if len(rows)>=2: tables.append(rows)
    for i,h in enumerate(headings): h["end_offset"]=headings[i+1]["heading_offset"] if i+1<len(headings) else offset
    return {"bold_terms":bold,"tables":tables,"headings":headings}


def _extract_pptx_structure(path, max_tables):
    from pptx import Presentation
    prs=Presentation(path); headings=[]; tables=[]; chunks=[]; offset=0
    for slide_no,slide in enumerate(prs.slides,1):
        texts=[]
        for shape in slide.shapes:
            if getattr(shape,"has_table",False):
                rows=[]
                for row in shape.table.rows:
                    vals=[c.text.strip() for c in row.cells]
                    if any(vals): rows.append(vals)
                if len(rows)>=2 and len(tables)<max_tables: tables.append(rows)
            if hasattr(shape,"text") and shape.text.strip(): texts.append(shape.text.strip())
        if texts:
            title=texts[0]
            if len(title.split())<=14: headings.append({"title":title[:120],"start_offset":offset+len(title)+1,"heading_offset":offset,"page_number":slide_no})
            block=f"Slide {slide_no}\n"+"\n".join(texts); chunks.append(block); offset+=len(block)+2
    for i,h in enumerate(headings): h["end_offset"]=headings[i+1]["heading_offset"] if i+1<len(headings) else offset
    return {"bold_terms":set(),"tables":tables,"headings":headings}


def _extract_spreadsheet_structure(path, ext, max_tables):
    tables=[]
    if ext==".xlsx":
        from openpyxl import load_workbook
        wb=load_workbook(path,read_only=True,data_only=True)
        for ws in wb.worksheets:
            rows=[]
            for row in ws.iter_rows(values_only=True):
                vals=["" if v is None else str(v).strip() for v in row]
                if any(vals): rows.append(vals)
            if len(rows)>=2 and len(tables)<max_tables: tables.append(rows[:500])
    elif ext==".xls":
        import xlrd
        book=xlrd.open_workbook(path,on_demand=True)
        for ws in book.sheets():
            rows=[]
            for r in range(min(ws.nrows,500)):
                vals=[str(v).strip() for v in ws.row_values(r)]
                if any(vals): rows.append(vals)
            if len(rows)>=2 and len(tables)<max_tables: tables.append(rows)
    else:
        from odf.opendocument import load
        from odf.table import Table,TableRow,TableCell
        from odf import teletype
        doc=load(path)
        for table in doc.getElementsByType(Table):
            rows=[]
            for row in table.getElementsByType(TableRow):
                vals=[teletype.extractText(c).strip() for c in row.getElementsByType(TableCell)]
                if any(vals): rows.append(vals)
            if len(rows)>=2 and len(tables)<max_tables: tables.append(rows)
    return {"bold_terms":set(),"tables":tables,"headings":[]}


def _extract_odt_structure(path, max_tables):
    from odf.opendocument import load
    from odf import teletype
    from odf.text import H,P
    from odf.table import Table,TableRow,TableCell
    doc=load(path); headings=[]; tables=[]; offset=0
    for node in doc.getElementsByType(H):
        txt=teletype.extractText(node).strip()
        if txt:
            headings.append({"title":txt[:120],"start_offset":offset+len(txt)+1,"heading_offset":offset,"page_number":None}); offset+=len(txt)+1
    for node in doc.getElementsByType(P): offset+=len(teletype.extractText(node))+1
    for table in doc.getElementsByType(Table)[:max_tables]:
        rows=[]
        for row in table.getElementsByType(TableRow):
            vals=[teletype.extractText(c).strip() for c in row.getElementsByType(TableCell)]
            if any(vals): rows.append(vals)
        if len(rows)>=2: tables.append(rows)
    for i,h in enumerate(headings): h["end_offset"]=headings[i+1]["heading_offset"] if i+1<len(headings) else offset
    return {"bold_terms":set(),"tables":tables,"headings":headings}


def _extract_text_headings_structure(path):
    text=_read_text_candidates(path)
    return {"bold_terms":set(),"tables":[],"headings":detect_heading_sections(text)}

def _extract_bold_terms(page) -> set:
    """Groups consecutive bold characters on a page into words/short
    phrases. pdfplumber doesn't expose a direct is_bold flag, but a
    character's fontname almost always includes "Bold" (e.g.
    "Arial-BoldMT", "Calibri-Bold") when the source document applied bold
    styling - this is the standard heuristic for detecting bold text from
    a PDF's embedded font metadata."""
    terms = set()
    try:
        chars = page.chars
    except Exception:
        return terms

    current_word = ""
    for ch in chars:
        font = (ch.get("fontname") or "")
        is_bold = "bold" in font.lower()
        char_text = ch.get("text", "")
        if is_bold and char_text and not char_text.isspace():
            current_word += char_text
        else:
            if len(current_word) >= 3:
                terms.add(current_word.strip(".,:;()"))
            current_word = ""
    if len(current_word) >= 3:
        terms.add(current_word.strip(".,:;()"))

    # Keep only plausible whole words/short terms - discard stray
    # single-character artefacts and anything absurdly long (a fully-bold
    # paragraph isn't a "term", it's just a stylistic heading).
    return {t for t in terms if t.isalpha() and 3 <= len(t) <= 40}

# ---------------------------------------------------------------------------
# Generic academic-document extraction + heading detection
# ---------------------------------------------------------------------------

def extract_document_text(path: str) -> str:
    """Extract readable academic text from every supported study format.

    The extractor is intentionally format-aware rather than treating every
    upload as a PDF. Structured formats keep useful ordering such as slide
    order, spreadsheet rows and document tables. Unsupported/corrupt files
    return an empty string so the worker can fail the upload cleanly.
    """
    ext = os.path.splitext(path)[1].lower()
    try:
        if ext == ".pdf":
            text = extract_text(path)
            min_chars = max(1, int(os.environ.get("OCR_MIN_TEXT_CHARS", "40")))
            return text if len(text.strip()) >= min_chars else _ocr_pdf(path)
        if ext in {".jpg", ".jpeg", ".png"}:
            return _ocr_image(path)
        if ext in {".txt", ".md", ".markdown", ".csv"}:
            return _extract_plain_or_delimited(path)
        if ext == ".rtf":
            return _extract_rtf(path)
        if ext == ".docx":
            return _extract_docx(path)
        if ext == ".pptx":
            return _extract_pptx(path)
        if ext == ".xlsx":
            return _extract_xlsx(path)
        if ext == ".xls":
            return _extract_xls(path)
        if ext == ".odt":
            return _extract_odt(path)
        if ext == ".ods":
            return _extract_ods(path)
        if ext in {".html", ".htm"}:
            return _extract_html(path)
        if ext == ".epub":
            return _extract_epub(path)
        if ext in {".doc", ".ppt"}:
            return _extract_legacy_office(path, ext)
    except Exception as exc:
        logger.warning("[pdf_service] %s extraction failed for %s: %s", ext or "unknown", path, exc)
    return ""


def _read_text_candidates(path: str) -> str:
    raw = open(path, "rb").read()
    # BOM-aware first, then common academic encodings.
    for encoding in ("utf-8-sig", "utf-16", "utf-16-le", "utf-16-be", "cp1252", "latin-1"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _extract_plain_or_delimited(path: str) -> str:
    ext = os.path.splitext(path)[1].lower()
    text = _read_text_candidates(path)
    if ext != ".csv":
        return text.strip()
    import csv
    import io as _io
    rows = csv.reader(_io.StringIO(text))
    return "\n".join(" | ".join(cell.strip() for cell in row) for row in rows if any(cell.strip() for cell in row)).strip()


def _extract_rtf(path: str) -> str:
    """Small dependency-free RTF text extractor; strips formatting/control words."""
    import re as _re
    text = _read_text_candidates(path)
    text = _re.sub(r"\\'[0-9a-fA-F]{2}", "", text)
    text = _re.sub(r"\\u-?\d+\??", "", text)
    text = _re.sub(r"\\[a-zA-Z]+-?\d* ?", "", text)
    text = text.replace("\\{", "{").replace("\\}", "}").replace("\\\\", "\\")
    text = text.replace("{", " ").replace("}", " ")
    return _clean_extracted_text(text)


def _extract_docx(path: str) -> str:
    from docx import Document
    doc = Document(path)
    chunks = []
    for p in doc.paragraphs:
        if p.text.strip():
            chunks.append(p.text.strip())
    for table in doc.tables:
        for row in table.rows:
            vals = [cell.text.strip() for cell in row.cells]
            if any(vals):
                chunks.append(" | ".join(vals))
    return "\n".join(chunks).strip()


def _extract_pptx(path: str) -> str:
    from pptx import Presentation
    prs = Presentation(path)
    chunks = []
    for slide_no, slide in enumerate(prs.slides, start=1):
        slide_text = []
        for shape in slide.shapes:
            if hasattr(shape, "text") and shape.text.strip():
                slide_text.append(shape.text.strip())
            if getattr(shape, "has_table", False):
                for row in shape.table.rows:
                    vals = [cell.text.strip() for cell in row.cells]
                    if any(vals):
                        slide_text.append(" | ".join(vals))
        if slide_text:
            chunks.append(f"Slide {slide_no}\n" + "\n".join(slide_text))
    return "\n\n".join(chunks).strip()


def _extract_xlsx(path: str) -> str:
    from openpyxl import load_workbook
    wb = load_workbook(path, read_only=True, data_only=True)
    chunks = []
    for ws in wb.worksheets:
        rows = []
        for row in ws.iter_rows(values_only=True):
            vals = ["" if v is None else str(v).strip() for v in row]
            if any(vals):
                rows.append(" | ".join(vals))
        if rows:
            chunks.append(f"Sheet: {ws.title}\n" + "\n".join(rows))
    return "\n\n".join(chunks).strip()


def _extract_xls(path: str) -> str:
    import xlrd
    book = xlrd.open_workbook(path, on_demand=True)
    chunks = []
    for sheet in book.sheets():
        rows = []
        for r in range(sheet.nrows):
            vals = [str(v).strip() for v in sheet.row_values(r)]
            if any(vals):
                rows.append(" | ".join(vals))
        if rows:
            chunks.append(f"Sheet: {sheet.name}\n" + "\n".join(rows))
    return "\n\n".join(chunks).strip()


def _extract_odt(path: str) -> str:
    from odf.opendocument import load
    from odf import teletype
    doc = load(path)
    chunks = []
    for element in doc.getElementsByType(__import__("odf.text", fromlist=["P"]).P):
        value = teletype.extractText(element).strip()
        if value:
            chunks.append(value)
    for table in doc.getElementsByType(__import__("odf.table", fromlist=["Table"]).Table):
        for row in table.getElementsByType(__import__("odf.table", fromlist=["TableRow"]).TableRow):
            cells = []
            for cell in row.getElementsByType(__import__("odf.table", fromlist=["TableCell"]).TableCell):
                cells.append(teletype.extractText(cell).strip())
            if any(cells):
                chunks.append(" | ".join(cells))
    return "\n".join(chunks).strip()


def _extract_ods(path: str) -> str:
    from odf.opendocument import load
    from odf import teletype
    from odf.table import Table, TableRow, TableCell
    doc = load(path)
    chunks = []
    for table in doc.getElementsByType(Table):
        rows = []
        for row in table.getElementsByType(TableRow):
            vals = [teletype.extractText(cell).strip() for cell in row.getElementsByType(TableCell)]
            if any(vals):
                rows.append(" | ".join(vals))
        if rows:
            chunks.append("\n".join(rows))
    return "\n\n".join(chunks).strip()


def _extract_html(path: str) -> str:
    from html.parser import HTMLParser

    class TextParser(HTMLParser):
        BLOCKS = {"p", "div", "section", "article", "h1", "h2", "h3", "h4", "h5", "h6", "li", "tr", "br", "pre"}
        SKIP = {"script", "style", "noscript", "svg"}
        def __init__(self):
            super().__init__(convert_charrefs=True)
            self.parts, self.skip_depth = [], 0
        def handle_starttag(self, tag, attrs):
            tag = tag.lower()
            if tag in self.SKIP: self.skip_depth += 1
            if tag in self.BLOCKS and self.parts and self.parts[-1] != "\n": self.parts.append("\n")
        def handle_endtag(self, tag):
            tag = tag.lower()
            if tag in self.SKIP and self.skip_depth: self.skip_depth -= 1
            if tag in self.BLOCKS: self.parts.append("\n")
        def handle_data(self, data):
            if not self.skip_depth and data.strip(): self.parts.append(data.strip())

    parser = TextParser()
    parser.feed(_read_text_candidates(path))
    return _clean_extracted_text(" ".join(parser.parts))


def _extract_epub(path: str) -> str:
    """Extract readable XHTML/HTML content from an EPUB without executing it."""
    import zipfile
    from html.parser import HTMLParser
    class P(HTMLParser):
        def __init__(self):
            super().__init__(convert_charrefs=True); self.parts=[]; self.skip=0
        def handle_starttag(self, tag, attrs):
            if tag.lower() in {"script","style","svg"}: self.skip += 1
        def handle_endtag(self, tag):
            if tag.lower() in {"script","style","svg"} and self.skip: self.skip -= 1
            if tag.lower() in {"p","div","section","h1","h2","h3","h4","h5","h6","li","br"}: self.parts.append("\n")
        def handle_data(self, data):
            if not self.skip and data.strip(): self.parts.append(data.strip())
    chunks=[]
    with zipfile.ZipFile(path) as zf:
        names=[n for n in zf.namelist() if n.lower().endswith((".xhtml",".html",".htm"))]
        for name in names[:500]:
            parser=P(); parser.feed(zf.read(name).decode("utf-8", errors="replace"))
            text=_clean_extracted_text(" ".join(parser.parts))
            if text: chunks.append(text)
    return "\n\n".join(chunks).strip()


def _extract_legacy_office(path: str, ext: str) -> str:
    import subprocess
    command = "antiword" if ext == ".doc" else "catppt"
    try:
        result = subprocess.run([command, path], capture_output=True, text=True, timeout=20)
        if result.returncode == 0 and result.stdout.strip():
            return result.stdout.strip()
    except (FileNotFoundError, subprocess.SubprocessError):
        pass
    # Do not try to interpret arbitrary binary bytes as reliable academic text.
    return ""


def _clean_extracted_text(text: str) -> str:
    lines=[]
    for raw in text.replace("\r", "\n").splitlines():
        line=re.sub(r"[ \t]+", " ", raw).strip()
        if line:
            lines.append(line)
    return "\n".join(lines).strip()

def detect_heading_sections(text: str, page_number=None):
    """Rule-based heading detector returning title + character offsets."""
    import re
    heading_re = re.compile(r"^(?:chapter|section|unit|part|module|topic|lesson)\s+[A-Za-z0-9IVXivx.\-: ]+$", re.IGNORECASE)
    markdown_re = re.compile(r"^#{1,6}\s+(.+)$")
    sections = []
    offset = 0
    for line in text.splitlines(True):
        raw = line.rstrip("\r\n")
        stripped = raw.strip()
        words = stripped.split()
        looks_like_heading = bool(stripped and 2 <= len(words) <= 12 and len(stripped) <= 120 and
                                  (heading_re.match(stripped) or
                                   (not re.search(r"[.!?]$", stripped) and
                                    (stripped.isupper() or sum(1 for w in words if w[:1].isupper()) >= max(1, len(words) - 1)))))
        md_match = markdown_re.match(stripped)
        if md_match:
            stripped_title = md_match.group(1).strip()
            if stripped_title:
                sections.append({"title": stripped_title[:120], "start_offset": offset + len(raw) + (len(line) - len(raw)),
                                 "heading_offset": offset, "page_number": page_number})
                offset += len(line)
                continue
        if looks_like_heading:
            sections.append({"title": stripped, "start_offset": offset + len(raw) + (len(line) - len(raw)),
                             "heading_offset": offset, "page_number": page_number})
        offset += len(line)
    return sections
