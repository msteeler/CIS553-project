"""Extract facts section by section, retaining source text and responses."""

import json
import os
from pathlib import Path

from dotenv import load_dotenv
from jsonschema import ValidationError, validate
from openai import AuthenticationError, OpenAI

from .chunking import chunk_payload, make_chunks
from .errors import failure_details


ROOT = Path(__file__).resolve().parents[1]


def extract_chunk(client, segments, model, prompt, schema, response_path):
    try:
        response = client.responses.create(
            model=model,
            instructions=prompt,
            input=chunk_payload(segments),
            text={"format": {"type": "json_schema", "name": "extraction", "strict": True, "schema": schema}},
            store=False,
        )
    except AuthenticationError as error:
        raise ValueError("API authentication failed (401). Set a valid OPENAI_API_KEY for the configured endpoint.") from error
    with response_path.open("x", encoding="utf-8") as handle:
        handle.write(response.model_dump_json(indent=2) + "\n")
    if response.status != "completed" or not response.output_text:
        raise ValueError("Extraction was incomplete or refused. Inspect " + str(response_path))
    try:
        value = json.loads(response.output_text)
        validate(value, schema)
    except (json.JSONDecodeError, ValidationError) as error:
        raise ValueError("Invalid extraction output; inspect " + str(response_path) + ": " + str(error)) from error
    return value, response


def extract_facts(pages, response_path, dry_run=False):
    chunks = make_chunks(pages)
    if not chunks:
        raise ValueError("No readable text to extract from; inspect the PDF or enable OCR.")
    response_path = Path(response_path)
    response_paths = [response_path] if len(chunks) == 1 else [
        response_path.with_name(response_path.stem + ".chunk-" + str(index) + response_path.suffix)
        for index in range(1, len(chunks) + 1)
    ]
    # Check every destination before sending the first request.
    for path in [response_path] + response_paths:
        if path.exists():
            raise FileExistsError("Response file already exists; choose another --output path: " + str(path))

    result = {"status": "prepared", "pages": pages, "chunks": [], "facts": [], "issues": []}
    for page in pages:
        if page["issue"] or not page["text"]:
            message = page["issue"] or "No extractable text; inspect the original page."
            result["issues"].append("Page " + str(page["page"]) + ": " + message)
    for index, (segments, path) in enumerate(zip(chunks, response_paths), start=1):
        result["chunks"].append({"id": "chunk-" + str(index), "status": "not_attempted",
                                 "segments": segments, "response_file": path.name})
    if len(chunks) > 1:
        result["issues"].append("Source split into sections. Missing statuses apply only within each chunk; repeated or conflicting facts require review.")
    if dry_run:
        return result

    load_dotenv(ROOT / ".env", override=False, interpolate=False)
    model = os.environ.get("OPENAI_MODEL")
    if not os.environ.get("OPENAI_API_KEY") or not model:
        raise ValueError("Set OPENAI_API_KEY and OPENAI_MODEL in .env before extraction.")
    prompt = (ROOT / "prompts/extract_requirements.txt").read_text(encoding="utf-8")
    schema = json.loads((ROOT / "schemas/extraction.json").read_text(encoding="utf-8"))
    response_path.parent.mkdir(parents=True, exist_ok=True)
    result.update(status="needs_review", model=model)
    with OpenAI(max_retries=2, timeout=60) as client:
        for chunk, path in zip(result["chunks"], response_paths):
            try:
                value, response = extract_chunk(client, chunk["segments"], model, prompt, schema, path)
            except Exception as error:
                failure = failure_details(error)
                chunk.update(status="failed", error=failure['message'], failure=failure)
                result["status"] = "incomplete"
                result["issues"].append(chunk["id"] + " failed: " + failure['message'])
                break
            chunk.update(status="completed", response_id=response.id, model=response.model)
            result["facts"].extend({"chunk_id": chunk["id"], **fact} for fact in value["facts"])
            result["issues"].extend(chunk["id"] + ": " + issue for issue in value["issues"])
    return result
