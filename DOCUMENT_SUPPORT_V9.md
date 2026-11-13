# StudyPulse Document Understanding v9

## Added
- Generic document-upload terminology while preserving the existing `pdf_uploads` database table.
- OCR fallback for scanned PDFs using PyMuPDF + Tesseract, bounded by `OCR_MAX_PAGES`.
- OCR ingestion for JPG/JPEG/PNG study-material images.
- Image signature/dimension validation and Pillow pixel limits.
- MCQ generation can now use 3 or 4 reliable source-derived choices instead of requiring four distinct answers in every source.

## OCR environment
```env
OCR_ENABLED=true
OCR_MAX_PAGES=25
OCR_LANGUAGE=eng
OCR_MIN_TEXT_CHARS=40
```
Tesseract is installed in the backend/worker container. If OCR is disabled or unavailable, the system does not invent text; the upload fails when no usable text can be extracted.

## Backward compatibility
The physical database table remains `pdf_uploads`, avoiding a destructive table rename. `PDFUpload` remains a Python alias of `DocumentUpload`. The legacy `pdf_uploads_enabled` flag and `total_pdf_uploads` health field remain available for older integrations.
