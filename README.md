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

This command splits readable text into bounded sections and makes one API
request per section. It creates ignored output files:

- `data/extraction/facts/Shipping_Schedule.json`: extracted facts, source page
  text, chunks, reading issues and a `needs_review` status after every request
  completes successfully.
- `data/extraction/facts/Shipping_Schedule.response.json`: the original API
  response for a single request. For multiple requests, the files are named
  `Shipping_Schedule.response.chunk-1.json`, `...chunk-2.json`, and so on.
  Responses are retained even if their output is incomplete or fails validation.

Evidence references use IDs such as `page-1` or `page-1-part-2`. Each saved
chunk contains its source segments with page numbers and character offsets
into the corresponding page text. Facts include `chunk_id` so their section
can be identified. Each model response is checked against `schemas/extraction.json`.
This checks the output format, not factual correctness: check each value and
quote against the original PDF. Reading failures remain listed in `issues`.

Each request contains at most 16,000 characters of serialized source input.
Long pages are split into pieces of up to 2,000 characters with 200 characters
of overlap. The preceding segment is also repeated across requests when it
fits. This keeps nearby context available without silently shortening the
source. An entirely unreadable PDF stops before a request.

Facts from different chunks are collected together; repeated facts and
cross-section conflicts are left for review. A `missing` fact means missing
within that chunk, not necessarily absent from the entire PDF.

If a request fails, further requests stop. Partial facts and chunk statuses
(`completed`, `failed`, `not_attempted`) are saved with `status: incomplete`,
and the command exits with an error. Requests are not retried automatically.
Existing facts and response files are protected from overwriting; use
`--output` with a new filename to start a fresh extraction.

To inspect the planned requests without an API key or API calls:

```bash
python extract_rfq.py extract path/to/document.pdf --dry-run
```

The preview is saved under `data/extraction/plans/` with `status: prepared`.
It contains source chunks and reading issues, but no extracted facts.

## Files

| File | Purpose |
|---|---|
| `extract_rfq.py` | Reads the command and saves the result |
| `rfq/readers.py` | Extracts native text or runs OCR, keeping page numbers and reading issues |
| `rfq/chunking.py` | Splits text with overlap, page references and character offsets |
| `rfq/extraction.py` | Processes chunks, saves responses and validates the facts format |
| `.env.example` | Template for local API credentials, endpoint and model |
| `requirements-extraction.txt` | Lists Python dependencies |
| `prompts/` and `schemas/` | Extraction instructions and required output formats; summarization is prepared for a later milestone |

## Next milestones

1. Summarize extracted facts.
2. Add evidence checks and a human review workflow.
3. Evaluate results against human-checked examples.

OCR currently runs only when a page has no extractable text. Images on pages
that also contain native text are not separately read. Skew correction and OCR
confidence reporting are not implemented yet. Text extraction and OCR do not
guarantee that table relationships or complex reading order are preserved.
LLM extraction uses readable text and cannot recover information missed by
the reader. Automatic quote verification and summary generation are later milestones.
