"""Check evidence against saved source text without calling an LLM."""

import re

def normalize_whitespace(text):
    text = re.sub(r'(?<=\w)-[ \t]*\n[ \t]*(?=\w)', '-', text)
    return " ".join(text.split())


def check_evidence(extraction):
    if not isinstance(extraction, dict) or not all(
        isinstance(extraction.get(key), list) for key in ["facts", "chunks", "pages"]
    ):
        raise ValueError("Provide an extraction JSON containing facts, chunks and pages.")
    if extraction.get("status") == "prepared":
        raise ValueError("A preview has no extracted facts to check.")

    report = {"status": "needs_review", "quotes_checked": 0, "quotes_matched": 0,
              "errors": [], "fact_checks": [], "source_issues": extraction.get("issues", [])}
    if extraction.get("status") not in {"needs_review", "reviewed", "human_reviewed", "machine_checked"}:
        report["errors"].append("Extraction is not complete; inspect its chunk statuses.")
    if not extraction["facts"]:
        report["errors"].append("No extracted facts are available to check.")
    pages = {page["page"]: page["text"] for page in extraction["pages"]}
    chunks = {}
    for chunk in extraction["chunks"]:
        if chunk["id"] in chunks:
            raise ValueError("Duplicate chunk ID: " + chunk["id"])
        chunks[chunk["id"]] = chunk
        if chunk.get("status") != "completed":
            report["errors"].append(chunk["id"] + " was not completed.")

    for index, fact in enumerate(extraction["facts"], start=1):
        errors = []
        chunk = chunks.get(fact.get("chunk_id"))
        if chunk is None:
            errors.append("Fact does not refer to a known chunk.")
        segments = {segment["id"]: segment for segment in chunk["segments"]} if chunk else {}
        evidence = fact.get("evidence", [])
        if fact.get("status") == "found":
            if fact.get("value") is None:
                errors.append("Found fact has no value.")
            if not evidence:
                errors.append("Found fact has no evidence.")
        for item in evidence:
            report["quotes_checked"] += 1
            segment = segments.get(item["segment_id"])
            if segment is None:
                errors.append("Unknown source segment: " + item["segment_id"])
                continue
            text = pages.get(segment["page"])
            if text is None or text[segment["start"]:segment["end"]] != segment["text"]:
                errors.append("Segment does not match its saved page text: " + item["segment_id"])
                continue
            quote = normalize_whitespace(item["quote"])
            if not quote or quote not in normalize_whitespace(segment["text"]):
                errors.append("Quote is empty or not an exact source excerpt: " + item["segment_id"])
                continue
            report["quotes_matched"] += 1
        report["fact_checks"].append({"fact_id": "fact-" + str(index), "scope": fact.get("scope"),
                                      "field": fact.get("field"), "errors": errors})

    report["facts_flagged"] = sum(bool(fact["errors"]) for fact in report["fact_checks"])
    if report["errors"] or report["facts_flagged"]:
        report["status"] = "issues_found"
    return report
