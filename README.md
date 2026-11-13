# RFQ document reader and fact extraction

Reads text from one PDF and saves it with page numbers. Pages with no
extractable text are rendered at 300 dpi and read with Tesseract OCR. Pages
that still have no text, and any OCR failures, are marked for inspection.
The `extract` command sends readable page text to the configured LLM and saves
shipment facts with their supporting quotes for human review.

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

## Extract shipment facts

Set up your local credentials once:

```bash
cp -n .env.example .env
```

Enter your own `OPENAI_API_KEY` in `.env`. The example contains the U-M endpoint
and the model used by the prototype. Keep `.env` local; it is ignored by Git.
The endpoint must support the Responses API and JSON schema structured output.
Existing environment variables take precedence over `.env`. If extraction
reports an authentication error (401), check the key for the configured endpoint.

```bash
python extract_rfq.py extract data/raw/70SBUR18Q00000333/Shipping_Schedule.pdf
```

This command makes one API request and creates two ignored output files:

- `data/extraction/facts/Shipping_Schedule.json`: extracted facts, source page
  text, reading issues and a `needs_review` status.
- `data/extraction/facts/Shipping_Schedule.response.json`: the original API
  response, retained even if its output is incomplete or fails validation.

Evidence references use IDs such as `page-1`, corresponding to the saved page
numbers. The returned facts are checked against `schemas/extraction.json`.
This checks the output format, not factual correctness: check each value and
quote against the original PDF. Reading failures remain listed in `issues`.

This milestone accepts up to 16,000 characters of serialized source input.
Longer inputs stop before an API request; no text is silently shortened. An
entirely unreadable PDF also stops before a request. Requests are not retried
automatically. Existing facts and response files are protected from overwriting;
use `--output` with a new filename to run another extraction.

## Files

| File | Purpose |
|---|---|
| `extract_rfq.py` | Reads the command and saves the result |
| `rfq/readers.py` | Extracts native text or runs OCR, keeping page numbers and reading issues |
| `rfq/extraction.py` | Calls the LLM, saves the response and validates the facts format |
| `.env.example` | Template for local API credentials, endpoint and model |
| `requirements-extraction.txt` | Lists Python dependencies |
| `prompts/` and `schemas/` | Extraction instructions and required output formats; summarization is prepared for a later milestone |

## Next milestones

1. Add long-document chunking.
2. Summarize extracted facts.
3. Add evidence checks and a human review workflow.
4. Evaluate results against human-checked examples.

OCR currently runs only when a page has no extractable text. Images on pages
that also contain native text are not separately read. Skew correction and OCR
confidence reporting are not implemented yet. Text extraction and OCR do not
guarantee that table relationships or complex reading order are preserved.
LLM extraction uses readable text and cannot recover information missed by
the reader. Automatic quote verification and summary generation are later milestones.
