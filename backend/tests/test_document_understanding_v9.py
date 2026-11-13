import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _load_pdf_service():
    path = ROOT / "app" / "services" / "pdf_service.py"
    spec = importlib.util.spec_from_file_location("pdf_service_v9_test", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_supported_extensions_include_images():
    text = (ROOT / "config.py").read_text()
    assert '"jpg", "jpeg", "png"' in text


def test_image_ocr_path_exists():
    mod = _load_pdf_service()
    assert callable(mod._ocr_image)
    assert callable(mod._ocr_pdf)


def test_ocr_image_extracts_visible_text(tmp_path):
    from PIL import Image, ImageDraw
    image_path = tmp_path / "study.png"
    image = Image.new("RGB", (1200, 240), "white")
    ImageDraw.Draw(image).text((40, 90), "Normalization reduces data redundancy.", fill="black")
    image.save(image_path)
    text = _load_pdf_service().extract_document_text(str(image_path))
    assert "Normalization" in text


def test_scanned_pdf_ocr_fallback(tmp_path):
    from PIL import Image, ImageDraw
    from reportlab.pdfgen import canvas
    from reportlab.lib.pagesizes import letter
    image_path = tmp_path / "page.png"
    pdf_path = tmp_path / "scanned.pdf"
    image = Image.new("RGB", (1400, 300), "white")
    ImageDraw.Draw(image).text((50, 100), "Normalization reduces data redundancy.", fill="black")
    image.save(image_path)
    c = canvas.Canvas(str(pdf_path), pagesize=letter)
    c.drawImage(str(image_path), 40, 400, width=520, height=110)
    c.save()
    text = _load_pdf_service().extract_document_text(str(pdf_path))
    assert "Normalization" in text
