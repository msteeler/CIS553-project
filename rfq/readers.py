"""Read PDF text and use OCR on pages with no extractable text."""

from pathlib import Path
import shutil
import subprocess
import tempfile

import pdfplumber


def ocr_page(page):
    engine = shutil.which("tesseract")
    if engine is None:
        raise RuntimeError("Tesseract is not installed or is not on PATH.")

    with tempfile.TemporaryDirectory(prefix="rfq-ocr-") as directory:
        image_path = Path(directory) / "page.png"
        page.to_image(resolution=300).original.save(image_path)
        result = subprocess.run(
            [engine, str(image_path), "stdout", "-l", "eng"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=60,
        )
        if result.returncode != 0:
            raise RuntimeError(result.stderr.strip() or "Tesseract failed.")
        return result.stdout.strip()


def read_pdf(source, use_ocr=True):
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
            method = "native" if text else "none"
            issue = None
            if not text and use_ocr:
                method = "ocr"
                try:
                    text = ocr_page(page)
                    if not text:
                        issue = "OCR found no text; inspect the original page."
                except Exception as error:
                    issue = "OCR failed: " + str(error)
            pages.append({"page": number, "text": text, "method": method, "issue": issue})
    return pages
