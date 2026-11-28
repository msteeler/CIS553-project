# RFQ document reading, extraction and summary

Reads text from one PDF and saves it with page numbers. Pages with no
extractable text are rendered at 300 dpi and read with Tesseract OCR. Pages
that still have no text, and any OCR failures, are marked for inspection.
The `extract` command sends readable page text to the configured LLM and saves
shipment facts with their supporting quotes for human review.
The `summarize` command turns a completed extraction into a plain-text summary
with links to the facts used by each statement.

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

## Check evidence quotes

```bash
python extract_rfq.py check data/extraction/facts/Shipping_Schedule.json
```

This local command writes `data/extraction/checks/Shipping_Schedule.json`
without API calls. It checks that evidence refers to the fact's own chunk,
that the cited segment matches its saved page text, and that each quote
appears in that segment. Whitespace differences are allowed; changed words,
punctuation and inserted `...` are not treated as exact matches. Found facts
without a value or evidence are also flagged.

The report lists affected fact IDs, counts matched quotes and retains source
issues. `issues_found` means problems were detected. Even when all quotes
match, the status remains `needs_review`: a match does not prove that a value,
table relationship or interpretation is correct. The source facts and summary
are preserved; this command does not repair, approve or rerun them. Previews
cannot be checked. Incomplete extractions are reported as issues.

Existing reports are protected from overwriting; use a new `.json` filename
with `--output` to create another report.

## Summarize extracted facts

After extraction completes successfully:

```bash
python extract_rfq.py summarize data/extraction/facts/Shipping_Schedule.json
```

This makes one API request using the existing summary prompt and schema. It
creates three ignored files under `data/extraction/summaries/`:

- `Shipping_Schedule.txt`: a plain-text summary with fact references.
- `Shipping_Schedule.json`: claims, their fact links, snapshots of supported
  input facts and unresolved issues, with `status: needs_review`.
- `Shipping_Schedule.response.json`: the original API response, retained even
  if its content is incomplete or fails validation.

IDs such as `fact-3` refer to the third fact in the source extraction's `facts`
list. Only facts marked `found` with a value and evidence can support summary
claims. Other facts become unresolved issues, and existing reading/extraction
issues are retained even if the model omits them. Claims must cite valid fact
IDs, but valid links alone do not prove that a statement is correct.

Previews and incomplete extractions cannot be summarized. This first summary
version accepts up to 64,000 characters of serialized facts and issues; larger
inputs stop before a request, without truncation. Requests are not retried
automatically. Existing summary, JSON and response files are protected from
overwriting; choose a new `.json` path with `--output` for another run.

## Run tests

The unit suite uses synthetic records and stubbed inputs. It makes no API
calls and needs no credentials, OCR or database. `tests/acceptance/` runs one
RFQ from reviewed facts through confirmation, estimation and vendor
recommendation, with one test per Phase II use case (UC04, UC05, UC08, UC09).

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-test.txt
python -m pytest
ruff check .
```

On Windows PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-test.txt
.\.venv\Scripts\python.exe -m pytest
```

Branch coverage for the measured modules:

```bash
python -m pytest --cov-branch --cov=rfq.checks --cov=rfq.chunking --cov=rfq.confirmation --cov=rfq.estimation --cov=rfq.quotations --cov=rfq.review_priority --cov-report=term-missing
```

GitHub Actions (`.github/workflows/ci.yml`) runs static analysis, a startup
check and the unit suite on every pull request and on pushes to `main`.

## Files

| File | Purpose |
|---|---|
| `extract_rfq.py` | Reads the command and saves the result |
| `rfq/readers.py` | Extracts native text or runs OCR, keeping page numbers and reading issues |
| `rfq/chunking.py` | Splits text with overlap, page references and character offsets |
| `rfq/extraction.py` | Processes chunks, saves responses and validates the facts format |
| `rfq/checks.py` | Compares evidence quotes with saved source segments and pages |
| `rfq/summarization.py` | Summarizes supported facts, validates fact links and renders plain text |
| `.env.example` | Template for local API credentials, endpoint and model |
| `requirements-extraction.txt` | Lists Python dependencies |
| `prompts/` and `schemas/` | Extraction/summary instructions and required output formats |

## Next milestones

1. Add a recorded human review workflow.
2. Evaluate results against human-checked examples.

OCR currently runs only when a page has no extractable text. Images on pages
that also contain native text are not separately read. Skew correction and OCR
confidence reporting are not implemented yet. Text extraction and OCR do not
guarantee that table relationships or complex reading order are preserved.
LLM extraction uses readable text and cannot recover information missed by
the reader. Quote checks compare against the saved reader output, so OCR errors
still require comparison with the original PDF. A recorded review workflow and
better table reading are later milestones.
