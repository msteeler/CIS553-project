"""Extract shipment facts from readable PDF pages with one model request."""

import json
import os
from pathlib import Path

from dotenv import load_dotenv
from jsonschema import ValidationError, validate
from openai import AuthenticationError, OpenAI


ROOT = Path(__file__).resolve().parents[1]
MAX_INPUT_CHARS = 16000


def extract_facts(pages, response_path):
    segments = [
        {"id": "page-" + str(page["page"]), "page": page["page"], "text": page["text"]}
        for page in pages if page["text"]
    ]
    if not segments:
        raise ValueError("No readable text to extract from; inspect the PDF or enable OCR.")
    reading_issues = []
    for page in pages:
        if page["issue"] or not page["text"]:
            message = page["issue"] or "No extractable text; inspect the original page."
            reading_issues.append("Page " + str(page["page"]) + ": " + message)
    payload = json.dumps({"segments": segments, "reading_issues": reading_issues}, ensure_ascii=False)
    if len(payload) > MAX_INPUT_CHARS:
        raise ValueError("This milestone supports up to 16,000 input characters. Long-document chunking is a later step.")

    load_dotenv(ROOT / ".env", override=False, interpolate=False)
    model = os.environ.get("OPENAI_MODEL")
    if not os.environ.get("OPENAI_API_KEY") or not model:
        raise ValueError("Set OPENAI_API_KEY and OPENAI_MODEL in .env before extraction.")
    prompt = (ROOT / "prompts/extract_requirements.txt").read_text(encoding="utf-8")
    schema = json.loads((ROOT / "schemas/extraction.json").read_text(encoding="utf-8"))

    response_path = Path(response_path)
    if response_path.exists():
        raise FileExistsError("Response file already exists; choose another --output path.")
    response_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with OpenAI(max_retries=0, timeout=60) as client:
            response = client.responses.create(
                model=model,
                instructions=prompt,
                input=payload,
                text={"format": {"type": "json_schema", "name": "extraction", "strict": True, "schema": schema}},
                store=False,
            )
    except AuthenticationError as error:
        raise ValueError("API authentication failed (401). Set a valid OPENAI_API_KEY for the configured endpoint.") from error
    with response_path.open("x", encoding="utf-8") as handle:
        handle.write(response.model_dump_json(indent=2) + "\n")
    if response.status != "completed" or not response.output_text:
        raise ValueError("Extraction was incomplete or refused. Inspect the saved response: " + str(response_path))
    try:
        value = json.loads(response.output_text)
        validate(value, schema)
    except (json.JSONDecodeError, ValidationError) as error:
        raise ValueError("Invalid extraction output; inspect " + str(response_path) + ": " + str(error)) from error

    return {
        "status": "needs_review",
        "model": response.model,
        "response_id": response.id,
        "pages": pages,
        "facts": value["facts"],
        "issues": reading_issues + value["issues"],
    }
