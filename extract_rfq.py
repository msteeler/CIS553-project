"""Read one RFQ PDF and save its text with page numbers."""

import argparse
from pathlib import Path

from rfq.readers import read_pdf


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["prepare"], help="Read PDF text")
    parser.add_argument("source", type=Path, help="Path to one PDF file")
    parser.add_argument("--output", type=Path, help="New text file to create")
    args = parser.parse_args()

    root = Path(__file__).resolve().parent
    output = args.output or root / "data/extraction/reading" / (args.source.stem + ".txt")

    try:
        if output.exists():
            raise FileExistsError("Output already exists; choose a different --output path.")
        pages = read_pdf(args.source)
        sections = ["Source: " + args.source.name]
        empty_pages = []
        for page in pages:
            text = page["text"]
            if not text:
                empty_pages.append(page["page"])
                text = "[No extractable text; inspect the original page.]"
            sections.append("=== Page " + str(page["page"]) + " ===\n" + text)

        output.parent.mkdir(parents=True, exist_ok=True)
        with output.open("x", encoding="utf-8") as handle:
            handle.write("\n\n".join(sections) + "\n")
    except Exception as error:
        parser.exit(1, "Error: " + str(error) + "\n")

    print("Saved:", output)
    print("Pages read:", len(pages))
    if empty_pages:
        print("Pages with no extractable text:", ", ".join(map(str, empty_pages)))
        print("Inspect these pages: they may be scans, images or blank pages.")


if __name__ == "__main__":
    main()
