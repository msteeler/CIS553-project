"""Summarize completed extraction results with links to supporting facts."""

import json
import os
from pathlib import Path

from dotenv import load_dotenv
from jsonschema import ValidationError, validate
from openai import AuthenticationError, OpenAI


ROOT = Path(__file__).resolve().parents[1]
MAX_SUMMARY_INPUT_CHARS = 64000


def summarize_facts(extraction, response_path):
    if extraction.get("status") != "needs_review":
        raise ValueError("Summarize a completed extraction, not a preview or incomplete result.")
    chunks = extraction.get("chunks", [])
    if not chunks or any(chunk.get("status") != "completed" for chunk in chunks):
        raise ValueError("Every extraction chunk must be completed before summarizing.")

    extraction_schema = json.loads((ROOT / "schemas/extraction.json").read_text(encoding="utf-8"))
    source_facts = extraction.get("facts", [])
    # chunk_id is application metadata, outside the model's extraction schema.
    validate({"facts": [{key: value for key, value in fact.items() if key != "chunk_id"}
                        for fact in source_facts], "issues": extraction.get("issues", [])}, extraction_schema)
    facts = []
    issues = list(extraction.get("issues", []))
    for index, fact in enumerate(source_facts, start=1):
        if fact["status"] == "found" and fact["value"] is not None and fact["evidence"]:
            facts.append({**fact, "id": "fact-" + str(index)})
        else:
            issues.append(fact["scope"] + " / " + fact["field"] + " in " + fact.get("chunk_id", "extraction")
                          + ": " + fact["status"] + "; not used as a supported summary fact.")
    if not facts:
        raise ValueError("No found facts with values and evidence are available to summarize.")
    payload = json.dumps({"facts": facts, "issues": issues}, ensure_ascii=False)
    if len(payload) > MAX_SUMMARY_INPUT_CHARS:
        raise ValueError("Summary input exceeds 64,000 characters. No facts were truncated; summarizing in sections is a later milestone.")

    response_path = Path(response_path)
    if response_path.exists():
        raise FileExistsError("Response file already exists; choose another --output path.")
    load_dotenv(ROOT / ".env", override=False, interpolate=False)
    model = os.environ.get("OPENAI_MODEL")
    if not os.environ.get("OPENAI_API_KEY") or not model:
        raise ValueError("Set OPENAI_API_KEY and OPENAI_MODEL in .env before summarizing.")
    prompt = (ROOT / "prompts/summarize.txt").read_text(encoding="utf-8")
    schema = json.loads((ROOT / "schemas/summary.json").read_text(encoding="utf-8"))
    response_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with OpenAI(max_retries=0, timeout=60) as client:
            response = client.responses.create(
                model=model,
                instructions=prompt,
                input=payload,
                text={"format": {"type": "json_schema", "name": "summary", "strict": True, "schema": schema}},
                store=False,
            )
    except AuthenticationError as error:
        raise ValueError("API authentication failed (401). Set a valid OPENAI_API_KEY for the configured endpoint.") from error
    with response_path.open("x", encoding="utf-8") as handle:
        handle.write(response.model_dump_json(indent=2) + "\n")
    if response.status != "completed" or not response.output_text:
        raise ValueError("Summary was incomplete or refused. Inspect " + str(response_path))
    try:
        value = json.loads(response.output_text)
        validate(value, schema)
    except (json.JSONDecodeError, ValidationError) as error:
        raise ValueError("Invalid summary output; inspect " + str(response_path) + ": " + str(error)) from error
    if not value["claims"]:
        raise ValueError("Summary contains no claims. Inspect " + str(response_path))
    fact_ids = {fact["id"] for fact in facts}
    for claim in value["claims"]:
        if not claim["text"].strip() or not claim["fact_ids"] or not set(claim["fact_ids"]) <= fact_ids:
            raise ValueError("Summary contains an empty claim or invalid fact links. Inspect " + str(response_path))
    return {
        "status": "needs_review",
        "model": response.model,
        "response_id": response.id,
        "facts": facts,
        "claims": value["claims"],
        "unresolved_issues": list(dict.fromkeys(issues + value["unresolved_issues"])),
    }


def summary_text(summary):
    lines = ["RFQ summary", "Status: needs_review", ""]
    for claim in summary["claims"]:
        lines.append("- " + claim["text"] + " [" + ", ".join(claim["fact_ids"]) + "]")
    if summary["unresolved_issues"]:
        lines.extend(["", "Unresolved issues:"])
        lines.extend("- " + issue for issue in summary["unresolved_issues"])
    return "\n".join(lines) + "\n"
