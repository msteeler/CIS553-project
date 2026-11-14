"""Read RFQ PDFs, extract facts, check evidence, or summarize saved facts."""

import argparse
import json
from pathlib import Path

from rfq.readers import read_pdf


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["prepare", "extract", "check", "summarize"], help="Read, extract, check evidence, or summarize")
    parser.add_argument("source", type=Path, help="PDF file, or extraction JSON for check/summarize")
    parser.add_argument("--output", type=Path, help="New output file to create")
    parser.add_argument("--no-ocr", action="store_true", help="Extract existing PDF text only")
    parser.add_argument("--dry-run", action="store_true", help="Preview extraction chunks without API requests")
    args = parser.parse_args()
    if args.dry_run and args.command != "extract":
        parser.error("--dry-run is available with extract only")
    if args.no_ocr and args.command in {"check", "summarize"}:
        parser.error("--no-ocr applies to PDF reading commands only")

    root = Path(__file__).resolve().parent
    folder, extension = ("facts", ".json") if args.command == "extract" else ("reading", ".txt")
    if args.command == "summarize":
        folder, extension = "summaries", ".json"
    if args.command == "check":
        folder, extension = "checks", ".json"
    if args.dry_run:
        folder = "plans"
    output = args.output or root / "data/extraction" / folder / (args.source.stem + extension)

    try:
        if output.exists():
            raise FileExistsError("Output already exists; choose a different --output path.")
        if args.command == "check":
            from rfq.checks import check_evidence

            if output.suffix.lower() != ".json":
                raise ValueError("Use a .json --output path for the evidence report.")
            extraction = json.loads(args.source.read_text(encoding="utf-8"))
            result = {"source": extraction.get("source"), "source_facts_file": args.source.name,
                      **check_evidence(extraction)}
            output.parent.mkdir(parents=True, exist_ok=True)
            with output.open("x", encoding="utf-8") as handle:
                json.dump(result, handle, indent=2, ensure_ascii=False)
                handle.write("\n")
            print("Saved evidence report:", output)
            print("Quotes matched:", result["quotes_matched"], "of", result["quotes_checked"])
            print("Facts flagged:", result["facts_flagged"])
            print("Status:", result["status"])
            print("Quote matches do not prove factual correctness; review the PDF.")
            return
        response_path = output.with_name(output.stem + ".response.json")
        if args.command in {"extract", "summarize"} and response_path.exists():
            raise FileExistsError("Response file already exists; choose another --output path.")
        if args.command == "summarize":
            from rfq.summarization import summarize_facts, summary_text

            if output.suffix.lower() != ".json":
                raise ValueError("Use a .json --output path; a companion .txt summary will also be created.")
            text_path = output.with_suffix(".txt")
            if text_path.exists():
                raise FileExistsError("Text summary already exists; choose another --output path.")
            extraction = json.loads(args.source.read_text(encoding="utf-8"))
            result = {"source": extraction.get("source"), "source_facts_file": args.source.name,
                      **summarize_facts(extraction, response_path)}
            with output.open("x", encoding="utf-8") as handle:
                json.dump(result, handle, indent=2, ensure_ascii=False)
                handle.write("\n")
            with text_path.open("x", encoding="utf-8") as handle:
                handle.write(summary_text(result))
            print("Saved summary:", text_path)
            print("Saved claims and fact links:", output)
            print("Original response:", response_path)
            print("Status: needs_review. Check the summary against its facts and the PDF.")
            return
        pages = read_pdf(args.source, use_ocr=not args.no_ocr)
        if args.command == "extract":
            from rfq.extraction import extract_facts

            result = {"source": args.source.name, **extract_facts(pages, response_path, dry_run=args.dry_run)}
            output.parent.mkdir(parents=True, exist_ok=True)
            with output.open("x", encoding="utf-8") as handle:
                json.dump(result, handle, indent=2, ensure_ascii=False)
                handle.write("\n")
            print("Saved:", output)
            print("Planned requests:", len(result["chunks"]))
            completed = sum(chunk["status"] == "completed" for chunk in result["chunks"])
            print("Completed requests:", completed)
            print("Facts extracted:", len(result["facts"]))
            if result["status"] == "prepared":
                print("Status: prepared. No API requests were made.")
                return
            if result["status"] == "incomplete":
                parser.exit(1, "Extraction incomplete. Partial results and reading issues are saved for inspection.\n")
            print("Status: needs_review. Check the facts and evidence against the PDF.")
            return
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
