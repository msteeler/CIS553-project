"""Create review drafts and export decisions with the reviewer's identity."""

import copy
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path

from jsonschema import validate

from .checks import check_evidence


ROOT = Path(__file__).resolve().parents[1]


def load_extraction(path):
    content = Path(path).read_bytes()
    data = json.loads(content)
    if data.get("status") not in {"needs_review", "reviewed", "human_reviewed", "machine_checked"}:
        raise ValueError("Review a completed extraction, not a preview or incomplete result.")
    if not data.get("chunks") or any(chunk.get("status") != "completed" for chunk in data["chunks"]):
        raise ValueError("All extraction chunks must be completed before review.")
    schema = json.loads((ROOT / "schemas/extraction.json").read_text(encoding="utf-8"))
    validate({"facts": [{key: value for key, value in fact.items() if key != "chunk_id"}
                        for fact in data["facts"]], "issues": data["issues"]}, schema)
    return data, hashlib.sha256(content).hexdigest()


def start_review(source_path, review_path):
    extraction, source_hash = load_extraction(source_path)
    if not extraction["facts"]:
        raise ValueError("There are no extracted facts to review.")
    checks = check_evidence(extraction)
    return {
        "status": "draft",
        "source_facts_file": os.path.relpath(Path(source_path).resolve(), Path(review_path).parent.resolve()),
        "source_sha256": source_hash,
        "reviewer": "",
        "issues_reviewed": False,
        "issue_notes": "",
        "source_issues": extraction["issues"],
        "remaining_issues": list(extraction["issues"]),
        "facts": [{"fact_id": "fact-" + str(index), "original": fact,
                   "check_errors": checks["fact_checks"][index - 1]["errors"],
                   "decision": "pending", "note": "", "replacement": None}
                  for index, fact in enumerate(extraction["facts"], start=1)],
    }


def save_review(review_path):
    review_path = Path(review_path)
    review = json.loads(review_path.read_text(encoding="utf-8"))
    source_path = review_path.parent / review["source_facts_file"]
    extraction, source_hash = load_extraction(source_path)
    if source_hash != review["source_sha256"]:
        raise ValueError("Source facts changed since this draft was created; start a new review.")
    reviewer = review.get("reviewer", "")
    if not isinstance(reviewer, str) or not reviewer.strip():
        raise ValueError("Enter the actual reviewer's name in reviewer.")
    if review.get("issues_reviewed") is not True:
        raise ValueError("Inspect the source issues and set issues_reviewed to true.")
    issue_notes = review.get("issue_notes", "")
    remaining_issues = review.get("remaining_issues", extraction["issues"])
    if not isinstance(remaining_issues, list) or any(not isinstance(issue, str) or not issue.strip() for issue in remaining_issues):
        raise ValueError("remaining_issues must be a list of nonempty strings; use [] if all issues are resolved.")
    remaining_issues = list(dict.fromkeys(issue.strip() for issue in remaining_issues))
    if not isinstance(issue_notes, str) or ((extraction["issues"] or remaining_issues != extraction["issues"]) and not issue_notes.strip()):
        raise ValueError("Explain your review of the source issues in issue_notes.")
    decisions = review.get("facts", [])
    ids = [entry["fact_id"] for entry in decisions]
    expected = ["fact-" + str(index) for index in range(1, len(extraction["facts"]) + 1)]
    if len(ids) != len(set(ids)) or set(ids) != set(expected):
        raise ValueError("The review must contain exactly one decision for every original fact.")
    by_id = {entry["fact_id"]: entry for entry in decisions}
    kept, recorded = [], []
    allowed_fields = {"scope", "field", "status", "value", "conditions", "evidence"}
    for fact_id, original in zip(expected, extraction["facts"]):
        entry = by_id[fact_id]
        if entry["original"] != original:
            raise ValueError(fact_id + ": leave original unchanged; put corrections in replacement.")
        decision, note = entry.get("decision"), entry.get("note", "")
        if decision not in {"accept", "correct", "reject"}:
            raise ValueError(fact_id + ": choose accept, correct or reject; pending decisions remain.")
        if not isinstance(note, str) or (decision != "accept" and not note.strip()):
            raise ValueError(fact_id + ": explain the correction or rejection in note.")
        replacement = entry.get("replacement")
        if decision == "correct":
            if not isinstance(replacement, dict) or not replacement or not set(replacement) <= allowed_fields:
                raise ValueError(fact_id + ": replacement must contain changed fact fields, without chunk_id.")
            fact = {**copy.deepcopy(original), **replacement}
            if fact == original:
                raise ValueError(fact_id + ": no correction was made; use accept if appropriate.")
        else:
            if replacement is not None:
                raise ValueError(fact_id + ": replacement is only allowed with decision correct.")
            fact = copy.deepcopy(original)
        if decision != "reject":
            kept.append(fact)
        recorded.append({"fact_id": fact_id, "decision": decision, "note": note})

    result = copy.deepcopy(extraction)
    result.update(status="reviewed", facts=kept, issues=remaining_issues)
    schema = json.loads((ROOT / "schemas/extraction.json").read_text(encoding="utf-8"))
    validate({"facts": [{key: value for key, value in fact.items() if key != "chunk_id"}
                        for fact in kept], "issues": result["issues"]}, schema)
    if kept:
        checks = check_evidence(result)
        flagged = [item["fact_id"] for item in checks["fact_checks"] if item["errors"]]
        if checks["errors"] or flagged:
            raise ValueError("Evidence errors remain in the proposed output. Correct or reject affected facts: " + ", ".join(flagged))
    result.pop("human_review", None)
    result["review"] = {
        "reviewer": reviewer.strip(), "reviewed_at": datetime.now(timezone.utc).isoformat(),
        "review_file": review_path.name, "source_facts_file": source_path.name,
        "source_sha256": source_hash, "issue_notes": issue_notes,
        "original_issues": extraction["issues"], "decisions": recorded,
    }
    return result
