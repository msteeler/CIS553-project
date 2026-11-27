"""Read, analyze, review and confirm an RFQ, then estimate an FTL quotation."""

import argparse
import json
from pathlib import Path

from rfq.readers import read_pdf


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["prepare", "extract", "check", "summarize", "review-start", "review-save", "confirm-start", "confirm-save", "estimate"])
    parser.add_argument("source", type=Path, help="Source PDF, saved JSON result, or review/confirmation draft")
    parser.add_argument("--output", type=Path, help="New output file to create")
    parser.add_argument("--no-ocr", action="store_true", help="Extract existing PDF text only")
    parser.add_argument("--dry-run", action="store_true", help="Preview extraction chunks without API requests")
    parser.add_argument("--summary", type=Path, help="Summary of reviewed facts for confirm-start")
    parser.add_argument("--rfq-id", help="RFQ identifier for confirm-start")
    parser.add_argument("--scope", help="Exact shipment scope from reviewed facts for confirm-start")
    parser.add_argument("--pricing", type=Path, help="Prepared pricing references for estimate")
    parser.add_argument("--dispatch", type=Path, help="Completed estimate request for estimate")
    args = parser.parse_args()
    if args.dry_run and args.command != "extract":
        parser.error("--dry-run is available with extract only")
    if args.no_ocr and args.command not in {"prepare", "extract"}:
        parser.error("--no-ocr applies to PDF reading commands only")
    if args.command == "confirm-start" and not all([args.summary, args.rfq_id, args.scope]):
        parser.error("confirm-start requires --summary, --rfq-id and --scope")
    if args.command == "estimate" and not all([args.pricing, args.dispatch]):
        parser.error("estimate requires --pricing and --dispatch")
    if args.command != "confirm-start" and any([args.summary, args.rfq_id, args.scope]):
        parser.error("--summary, --rfq-id and --scope apply to confirm-start only")
    if args.command != "estimate" and any([args.pricing, args.dispatch]):
        parser.error("--pricing and --dispatch apply to estimate only")

    root = Path(__file__).resolve().parent
    folder, extension = ("facts", ".json") if args.command == "extract" else ("reading", ".txt")
    if args.command == "summarize":
        folder, extension = "summaries", ".json"
    if args.command == "check":
        folder, extension = "checks", ".json"
    if args.command in {"review-start", "review-save"}:
        folder, extension = ("reviews" if args.command == "review-start" else "reviewed"), ".json"
    if args.command in {"confirm-start", "confirm-save", "estimate"}:
        folder = {"confirm-start": "confirmation_drafts", "confirm-save": "confirmed", "estimate": "estimates"}[args.command]
        extension = ".json"
    if args.dry_run:
        folder = "plans"
    output = args.output or root / "data/extraction" / folder / (args.source.stem + extension)

    try:
        if output.exists():
            raise FileExistsError("Output already exists; choose a different --output path.")
        if args.command in {"confirm-start", "confirm-save", "estimate"}:
            from rfq.confirmation import read_record, save_confirmation, start_confirmation

            if output.suffix.lower() != ".json":
                raise ValueError("Use a new .json output path.")
            if args.command == "confirm-start":
                result = start_confirmation(args.source, args.summary, output, args.rfq_id, args.scope)
            elif args.command == "confirm-save":
                result = save_confirmation(args.source)
            else:
                from rfq.estimation import estimate_quotation

                confirmed, confirmed_hash = read_record(args.source)
                pricing, pricing_hash = read_record(args.pricing)
                dispatch, dispatch_hash = read_record(args.dispatch)
                result = estimate_quotation(confirmed, pricing, dispatch)
                result["input_sha256"] = {"confirmed": confirmed_hash, "pricing": pricing_hash, "dispatch": dispatch_hash}
            output.parent.mkdir(parents=True, exist_ok=True)
            with output.open("x", encoding="utf-8") as handle:
                json.dump(result, handle, indent=2, ensure_ascii=False)
                handle.write("\n")
            print("Saved:", output)
            print("Status:", result["status"])
            if args.command == "confirm-start":
                print("Check the original PDF, complete requirements/provenance and review every summary claim.")
                print("Fields without a selected value:", ", ".join(key for key, entry in result["requirements"].items() if entry["value"] is None) or "none")
            elif args.command == "confirm-save":
                print("Requirements revision:", result["requirements_revision"])
            else:
                print("Prototype FTL estimate: USD", result["breakdown_usd"]["total"])
                print("Breakdown (USD):", json.dumps(result["breakdown_usd"]))
            return
        if args.command in {"review-start", "review-save"}:
            from rfq.review import save_review, start_review

            if output.suffix.lower() != ".json":
                raise ValueError("Use a .json --output path for review files.")
            result = start_review(args.source, output) if args.command == "review-start" else save_review(args.source)
            output.parent.mkdir(parents=True, exist_ok=True)
            with output.open("x", encoding="utf-8") as handle:
                json.dump(result, handle, indent=2, ensure_ascii=False)
                handle.write("\n")
            print("Saved:", output)
            if args.command == "review-start":
                print("Edit reviewer, issue notes and each decision while checking the original PDF.")
                print("All decisions are pending; no facts have been accepted automatically.")
            else:
                print("Status: reviewed. Decisions and reviewer identity are recorded; any new summary still needs review.")
            return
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
            from rfq.confirmation import read_record

            extraction, facts_hash = read_record(args.source)
            result = {"source": extraction.get("source"), "source_facts_file": args.source.name,
                      "source_facts_sha256": facts_hash, **summarize_facts(extraction, response_path)}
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
