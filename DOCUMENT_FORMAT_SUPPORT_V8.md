# StudyPulse Document Understanding & Format Support v8

StudyPulse now treats uploaded study material as **academic documents**, not only PDFs.

## Supported formats

| Format | Extension(s) | Extraction | Structured evidence |
|---|---|---|---|
| PDF | `.pdf` | pdfplumber → pypdf → pdfminer fallback | headings, bold terms, tables, page-aware headings |
| Word | `.doc`, `.docx` | antiword/catdoc for legacy `.doc`; python-docx for `.docx` | headings/tables/bold terms for `.docx` |
| PowerPoint | `.ppt`, `.pptx` | catppt for legacy `.ppt`; python-pptx for `.pptx` | slide order, tables, slide headings |
| Plain text | `.txt` | UTF-8/UTF-16/CP1252/Latin-1 | heading heuristics |
| Markdown | `.md`, `.markdown` | native text | Markdown headings |
| Rich Text | `.rtf` | dependency-free control-word stripping | text/heading heuristics |
| CSV | `.csv` | Python CSV parser | rows preserved as table-like text |
| Excel | `.xls`, `.xlsx` | xlrd/openpyxl | sheets and rows as tables |
| OpenDocument | `.odt`, `.ods` | odfpy | headings and tables |
| Web document | `.html`, `.htm` | stdlib HTML parser | visible text only; scripts/styles ignored |
| eBook | `.epub` | ZIP/XHTML parser | chapter text; scripts/styles ignored |

## Safety

Uploads are still subject to the global size limit and extension/content validation. ZIP-based formats (`docx`, `pptx`, `xlsx`, `odt`, `ods`, `epub`) are inspected for archive bombs/oversized internal members before processing.

Legacy Office formats are not interpreted as arbitrary binary text. They use the installed `antiword`/`catppt` tools; if those tools cannot extract the file, the upload fails cleanly instead of generating unreliable questions.

## Question-engine impact

The question engine receives the extracted text plus structural evidence where available. Table-derived questions now retain the table row/cell as source evidence, so the v7 source-grounded validator can judge them against the material instead of judging the generated question against itself.

This remains a deterministic/rule-based pipeline. It does **not** claim LLM-level semantic understanding unless an actual model provider is configured and used.
