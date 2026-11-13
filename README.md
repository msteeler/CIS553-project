# RFQ document reader

Reads text from one PDF and saves it with page numbers. Pages with no
extractable text are rendered at 300 dpi and read with Tesseract OCR. Pages
that still have no text, and any OCR failures, are marked for inspection.

## Setup

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-extraction.txt
```

Install Tesseract separately for OCR. On macOS:

```bash
brew install tesseract
```

OCR uses Tesseract's English language data (`eng`). If Tesseract is unavailable,
the reader still extracts native text and records an issue on pages needing OCR.

The RFQ dataset is managed with DVC. See [DATA_WORKFLOW.md](DATA_WORKFLOW.md)
for access and download instructions.

## Read a PDF

```bash
python extract_rfq.py prepare data/raw/70SBUR18Q00000333/Shipping_Schedule.pdf
```

The default output is `data/extraction/reading/Shipping_Schedule.txt`. To choose
another output file:

```bash
python extract_rfq.py prepare path/to/document.pdf --output data/extraction/reading/example.txt
```

Existing output files are protected from overwriting. Choose another output
name when running the same document again. Generated output is ignored by Git.

## Read a scanned PDF

```bash
python extract_rfq.py prepare data/raw/12505B20S1007110/Requirements.pdf
```

The console lists pages where OCR was attempted, and the saved text labels
those pages. Review OCR text against the original PDF before using its values.
To read existing PDF text without OCR:

```bash
python extract_rfq.py prepare path/to/document.pdf --no-ocr
```

## Files

| File | Purpose |
|---|---|
| `extract_rfq.py` | Reads the command and saves the result |
| `rfq/readers.py` | Extracts native text or runs OCR, keeping page numbers and reading issues |
| `requirements-extraction.txt` | Lists the PDF reader dependency |
| `prompts/` and `schemas/` | Instructions and output formats prepared for future AI integration |

## Next milestones

1. Connect the extraction prompt and schema to an LLM.
2. Summarize extracted facts.
3. Add checks and human review.
4. Evaluate results against human-checked examples.

OCR currently runs only when a page has no extractable text. Images on pages
that also contain native text are not separately read. Skew correction and OCR
confidence reporting are not implemented yet. Text extraction and OCR do not
guarantee that table relationships or complex reading order are preserved.
LLM processing is a later milestone.
