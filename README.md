# RFQ document reader

The first implementation milestone reads existing text from one PDF and saves
it with page numbers. Pages without extractable text are marked for inspection;
they may be scans, images or blank pages.

## Setup

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-extraction.txt
```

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

## Files

| File | Purpose |
|---|---|
| `extract_rfq.py` | Reads the command and saves the result |
| `rfq/readers.py` | Extracts PDF text with page numbers |
| `requirements-extraction.txt` | Lists the PDF reader dependency |
| `prompts/` and `schemas/` | Instructions and output formats prepared for future AI integration |

## Next milestones

1. Add OCR for pages that need it.
2. Connect the extraction prompt and schema to an LLM.
3. Summarize extracted facts.
4. Add checks and human review.
5. Evaluate results against human-checked examples.

OCR, table structure extraction and LLM processing are not part of this first
implementation milestone. Text extraction alone does not guarantee that table
relationships or complex reading order are preserved.
