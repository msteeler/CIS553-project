"""Extract existing text from a PDF, keeping page numbers."""

from pathlib import Path

import pdfplumber


def read_pdf(source):
    source = Path(source)
    if not source.is_file():
        raise ValueError("Provide an existing PDF file: " + str(source))
    if source.suffix.lower() != ".pdf":
        raise ValueError("This version supports PDF files only.")

    pages = []
    with pdfplumber.open(source) as document:
        if not document.pages:
            raise ValueError("The PDF contains no pages.")
        for number, page in enumerate(document.pages, start=1):
            text = (page.extract_text() or "").strip()
            pages.append({"page": number, "text": text})
    return pages
