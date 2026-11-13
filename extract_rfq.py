"""Read one RFQ PDF, using OCR when needed, and save text with page numbers."""

import argparse
from pathlib import Path

from rfq.readers import read_pdf


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["prepare"], help="Read PDF text")
    parser.add_argument("source", type=Path, help="Path to one PDF file")
    parser.add_argument("--output", type=Path, help="New text file to create")
    parser.add_argument("--no-ocr", action="store_true", help="Extract existing PDF text only")
    args = parser.parse_args()

    root = Path(__file__).resolve().parent
    output = args.output or root / "data/extraction/reading" / (args.source.stem + ".txt")

    try:
        if output.exists():
            raise FileExistsError("Output already exists; choose a different --output path.")
        pages = read_pdf(args.source, use_ocr=not args.no_ocr)
        sections = ["Source: " + args.source.name]
        empty_pages = []
        for page in pages:
            text = page["text"]
            if not text:
                empty_pages.append(page["page"])
                text = "[No extractable text; inspect the original page.]"
            notes = []
            if page["method"] == "ocr":
                notes.append("[OCR attempted on this page.]")
            if page["issue"]:
                notes.append("[Reading issue: " + page["issue"] + "]")
            sections.append("=== Page " + str(page["page"]) + " ===\n" + "\n".join(notes + [text]))

        output.parent.mkdir(parents=True, exist_ok=True)
        with output.open("x", encoding="utf-8") as handle:
            handle.write("\n\n".join(sections) + "\n")
    except Exception as error:
        parser.exit(1, "Error: " + str(error) + "\n")

    print("Saved:", output)
    print("Pages read:", len(pages))
    ocr_pages = [page["page"] for page in pages if page["method"] == "ocr"]
    if ocr_pages:
        print("OCR attempted on pages:", ", ".join(map(str, ocr_pages)))
    for page in pages:
        if page["issue"]:
            print("Page " + str(page["page"]) + ": " + page["issue"])
    if empty_pages:
        print("Pages with no extractable text:", ", ".join(map(str, empty_pages)))
        print("Inspect these pages: they may be scans, images or blank pages.")


if __name__ == "__main__":
    main()
