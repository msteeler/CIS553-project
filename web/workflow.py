"""Filesystem adapters for the existing RFQ functions, using server-owned paths."""

import json
from uuid import uuid4

from rfq.checks import check_evidence
from rfq.chunking import make_chunks
from rfq.confirmation import FIELDS, read_record, save_confirmation
from rfq.extraction import extract_facts
from rfq.readers import read_pdf
from rfq.review import start_review
from rfq.summarization import summarize_facts, summary_text
from rfq.automation import assisted_draft, checked_extraction, shipment_scopes
from rfq.review_priority import priorities


ARTIFACTS = {"reading", "facts", "checked", "checks", "review_draft", "reviewed", "summary", "confirmation_draft", "confirmed", "comparison", "recommendation", "selection"}


def save_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as handle:
        json.dump(data, handle, indent=2, ensure_ascii=False, allow_nan=False)
        handle.write("\n")


def artifact_path(directory, name):
    return directory / (name + "-" + uuid4().hex[:12] + ".json")


def document_pages(directory, record):
    pages = []
    if record["description"].strip():
        pages.append({"page": 1, "text": record["description"], "method": "manual", "issue": None,
                      "document": "Manual RFQ description", "document_page": 1})
    for document in record["documents"]:
        for page in read_pdf(directory / document["file"]):
            pages.append({**page, "page": len(pages) + 1, "document": document["name"], "document_page": page["page"]})
    if not pages:
        raise ValueError("Upload a PDF or enter an RFQ description before analysis.")
    if len(make_chunks(pages)) > 20:
        raise ValueError("This local version supports up to 20 extraction requests per analysis. Select a smaller document package.")
    return pages


def extract(directory, record, progress):
    progress("reading")
    pages = document_pages(directory.parent, record)
    save_json(directory / "pages.json", pages)
    progress("extracting")
    result = {"source": record["title"], **extract_facts(pages, directory / "extraction.response.json")}
    save_json(directory / "facts.json", result)
    if result["status"] != "needs_review":
        raise ValueError("Extraction incomplete. Partial results are saved; check the endpoint/key and retry with a new run.")
    save_json(directory / "checks.json", check_evidence(result))
    save_json(directory / "review-draft.json", start_review(directory / "facts.json", directory / "review-draft.json"))
    artifacts = {name:str((directory / filename).relative_to(directory.parent)) for name,filename in
                 [('facts','facts.json'),('checks','checks.json'),('review_draft','review-draft.json')]}
    checked = checked_extraction(result)
    save_json(directory / 'checked.json',checked)
    artifacts['checked'] = str((directory / 'checked.json').relative_to(directory.parent))
    if checked['facts']:
        prepared = {**record,'artifacts':artifacts}
        artifacts.update(summarize(directory,prepared,progress))
    return artifacts


def summarize(directory, record, progress):
    progress("summarizing")
    facts_path = directory.parent / (record['artifacts'].get('checked') or record["artifacts"]["reviewed"])
    facts, digest = read_record(facts_path)
    result = {"source": facts["source"], "source_facts_sha256": digest,
              **summarize_facts(facts, directory / "summary.response.json")}
    result['unresolved_issues'] = list(dict.fromkeys([*result.get('unresolved_issues', []),
        *[item['field'] + ': source proposal excluded pending review.' for item in facts.get('automation', {}).get('exceptions', [])],
        *facts.get('automation', {}).get('reading_errors', [])]))
    save_json(directory / "summary.json", result)
    (directory / "summary.txt").write_text(summary_text(result), encoding="utf-8")
    artifacts = {'summary':str((directory / 'summary.json').relative_to(directory.parent))}
    edits = record.get('review_inputs') or {}
    if len(shipment_scopes(facts['facts'])) == 1 or edits.get('scope') in shipment_scopes(facts['facts']):
        draft = assisted_draft(facts_path,directory/'summary.json',directory/'confirmation-draft.json',record['id'],edits)
        save_json(directory/'confirmation-draft.json',draft)
        artifacts['confirmation_draft'] = str((directory/'confirmation-draft.json').relative_to(directory.parent))
    return artifacts


def review_inputs(value, source):
    """Accept form values only; fact IDs and source evidence stay server-owned."""
    if not isinstance(value, dict) or set(value) != {'scope', 'requirements'} or value['scope'] not in shipment_scopes(source['facts']):
        raise ValueError('Choose a shipment from the extracted results.')
    fields = value['requirements']
    if not isinstance(fields, dict) or set(fields) != set(FIELDS):
        raise ValueError('Keep the nine shipment fields in the review form.')
    for entry in fields.values():
        if not isinstance(entry, dict) or set(entry) != {'value', 'note'} or not isinstance(entry['note'], str):
            raise ValueError('Supply each shipment value and its input note.')
    return value


def repair_exceptions(directory, record, edits, username):
    if not isinstance(edits,dict) or not isinstance(edits.get('facts'),list) or any(not isinstance(entry,dict) or not isinstance(entry.get('fact_id'),str) for entry in edits['facts']):
        raise ValueError('Supply the detected-issue repairs as fact records.')
    source, _ = read_record(directory / record['artifacts']['facts'])
    decisions = {entry['fact_id']:entry for entry in edits.get('facts',[])}
    checked = checked_extraction(source,decisions)
    checked['automation'].update(repair_submitted_by=username)
    path = artifact_path(directory,'checked')
    save_json(path,checked)
    return {'checked':path.name}


def confirm_analysis(directory, record, edits, final, user):
    path = artifact_path(directory,'confirmation-draft')
    facts_path = directory / (record['artifacts'].get('checked') or record['artifacts']['reviewed'])
    draft = assisted_draft(facts_path,directory/record['artifacts']['summary'],path,record['id'],edits)
    draft['reviewer'] = user['display_name']
    if final:
        # This is one explicit overall confirmation, not individual fact/claim labels.
        draft.update(requirements_complete=True,summary_complete=True,
                     issue_notes='Whole-shipment confirmation by '+user['display_name']+'. User-entered values are distinguished from source facts.')
    save_json(path,draft)
    result = {'confirmation_draft':path.name}
    if final:
        pending = [field.replace('_',' ') for field,item in priorities({'confirmation_draft':draft})['requirements'].items() if item['state'] != 'ready']
        if pending:
            raise ValueError('Complete or clarify: '+', '.join(pending)+'. No individual acceptance clicks are required.')
        confirmed = save_confirmation(path,overall=True)
        confirmed.update(input_basis=draft['workflow']['input_basis'],source_overrides=draft['workflow']['source_overrides'])
        values = confirmed['requirements']
        confirmed['shipment_summary'] = f"{values['cargo']}. From {values['origin']} to {values['destination']}. Total weight: {values['weight']['amount']} {values['weight']['unit']}. Service: {values['transportation']}."
        confirmed['confirmation'].update(actor_user_id=user['id'],actor_username=user['username'],automatically_checked=True)
        target = artifact_path(directory,'confirmed')
        save_json(target,confirmed)
        result['confirmed'] = target.name
    return result
