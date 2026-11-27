"""Confirm one reviewed shipment and summary without changing AI/source files."""

import copy
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
import hashlib
import json
import os
from pathlib import Path
import re
from zoneinfo import ZoneInfo

from jsonschema import validate

from .checks import check_evidence
from .review import load_extraction


ROOT = Path(__file__).resolve().parents[1]
FIELDS = tuple(json.loads((ROOT / "schemas/shipment.json").read_text())["required"])


def read_record(path):
    content = Path(path).read_bytes()
    return json.loads(content), hashlib.sha256(content).hexdigest()


def number(value, name, *, positive=False):
    if isinstance(value, bool) or not isinstance(value, (str, int, float, Decimal)):
        raise ValueError(name + " must be a number.")
    try:
        result = Decimal(str(value))
    except InvalidOperation:
        raise ValueError(name + " must be a decimal number.") from None
    if not result.is_finite() or result < 0 or (positive and result == 0):
        raise ValueError(name + " must be finite and " + ("positive." if positive else "nonnegative."))
    return result


def validate_requirement_value(field, value):
    if field == 'weight':
        number(value['amount'], 'Shipment weight', positive=True)
    elif field == 'dimensions':
        for measurement in value['values']:
            number(measurement, 'Shipment dimension', positive=True)
    elif field in {'pickup_window', 'delivery_window'}:
        start, end = [date.fromisoformat(value[key]) if value[key] is not None else None for key in ['start', 'end']]
        if start is None and end is None:
            raise ValueError(field + ' needs at least one verified ISO date (YYYY-MM-DD).')
        if start and end and start > end:
            raise ValueError(field + ': start is later than end.')
        return start, end


def validate_requirements(requirements):
    schema = json.loads((ROOT / "schemas/shipment.json").read_text())
    validate(requirements, schema)
    for field in ['weight', 'dimensions']:
        validate_requirement_value(field, requirements[field])
    windows = {}
    for field in ["pickup_window", "delivery_window"]:
        windows[field] = validate_requirement_value(field, requirements[field])
    validate_delivery_order(windows['pickup_window'], windows['delivery_window'])


def validate_delivery_order(pickup, delivery):
    earliest_pickup = next(value for value in pickup if value)
    latest_delivery = delivery[1] or delivery[0]
    if earliest_pickup > latest_delivery:
        raise ValueError("Delivery cannot precede pickup.")


def supported_facts(extraction):
    return [{**fact, "id": "fact-" + str(index)}
            for index, fact in enumerate(extraction["facts"], start=1)
            if fact["status"] == "found" and fact["value"] is not None and fact["evidence"]]


def requirements_revision(scope, requirements, source_requirements):
    data = {"scope": scope, "requirements": requirements, "source_requirements": source_requirements}
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def transportation_mode(value):
    """Normalize explicit mode labels; do not infer a mode from transport rules."""
    if not isinstance(value, str):
        return None
    label = ' '.join(value.casefold().replace('-', ' ').split())
    if re.fullmatch(r'ftl|full truck ?load(?: \(ftl\))?', label):
        return 'FTL'
    if re.fullmatch(r'ltl|less than truck ?load(?: \(ltl\))?', label):
        return 'LTL'
    return None


def compiled_conditions(facts):
    special = [fact for fact in facts if fact['field'] in {'equipment','temperature','hazmat','handling','responsibility','other_requirement','pickup_rule','delivery_rule'}]
    special += [fact for fact in facts if fact['field'] == 'transportation' and transportation_mode(fact['value']) is None]
    values = [str(fact['value']) for fact in special] + [text for fact in facts for text in fact['conditions']]
    return {'value':list(dict.fromkeys(values)), 'fact_ids':[fact['id'] for fact in facts if fact in special or fact['conditions']], 'note':''}


def listed_pickup_facts(value, facts):
    if not isinstance(value, dict) or not value.get('start') or value.get('start') != value.get('end'):
        return []
    return [fact['id'] for fact in facts if fact['field'] == 'pickup_schedule' and isinstance(fact['value'], str)
            and value['start'] in [row.strip() for row in fact['value'].split(',')]]


def requirement_basis(field, entry, facts):
    ids = entry['fact_ids']
    if ids and all(item in facts and facts[item]['field'] == field and facts[item]['value'] == entry['value'] for item in ids):
        return 'source_fact'
    if field == 'pickup_window' and ids and set(ids) <= set(listed_pickup_facts(entry['value'], facts.values())):
        return 'source_derived'
    if field == 'transportation' and ids and all(facts[item]['field'] == field and transportation_mode(facts[item]['value']) == entry['value'] for item in ids):
        return 'source_derived'
    compiled = compiled_conditions(list(facts.values()))
    if field == 'special_requirements' and entry['value'] == compiled['value'] and set(ids) == set(compiled['fact_ids']):
        return 'source_derived'
    return 'user_supplied'


def shipment_requirements(extraction, scope):
    """Project one shipment without a model call, file write or human approval."""
    facts = supported_facts(extraction)
    if scope not in {fact["scope"] for fact in extraction["facts"]}:
        raise ValueError("Select an exact shipment --scope from the reviewed facts; scopes are not merged automatically.")
    selected = [fact for fact in facts if fact["scope"] in {scope, "package"}]
    requirements = {}
    for field in FIELDS:
        candidates = [fact for fact in selected if fact["field"] == field and fact["scope"] == scope]
        if not candidates and (field in {'cargo', 'transportation'} or len({fact['scope'] for fact in facts if fact['scope'] != 'package'}) == 1):
            candidates = [fact for fact in selected if fact['field'] == field and fact['scope'] == 'package']
        if field == 'transportation':
            candidates = [fact for fact in candidates if transportation_mode(fact['value'])]
        values = {json.dumps(transportation_mode(fact['value']) if field == 'transportation' else fact["value"], sort_keys=True) for fact in candidates}
        unique = len(values) == 1
        requirements[field] = {
            "value": (transportation_mode(candidates[0]['value']) if field == 'transportation' else copy.deepcopy(candidates[0]["value"])) if unique else None,
            "fact_ids": [fact["id"] for fact in candidates] if unique else [], "note": "",
        }
    compiled = compiled_conditions(selected)
    if compiled['value']: requirements['special_requirements'] = compiled
    return requirements, selected


def start_confirmation(facts_path, summary_path, draft_path, rfq_id, scope):
    extraction, facts_hash = load_extraction(facts_path)
    if extraction['status'] != 'machine_checked' and (extraction["status"] != "reviewed" or not extraction.get("review", {}).get("reviewer")):
        raise ValueError("Save the fact review before confirming an analysis.")
    checks = check_evidence(extraction)
    if checks["errors"] or checks["facts_flagged"]:
        raise ValueError("Resolve evidence errors in the fact review first.")
    summary, summary_hash = read_record(summary_path)
    facts = supported_facts(extraction)
    if (summary.get("status") != "needs_review" or summary.get("source") != extraction.get("source")
            or summary.get("facts") != facts
            or summary.get("source_facts_sha256", facts_hash) != facts_hash):
        raise ValueError("The summary must use this exact reviewed extraction; regenerate it if facts changed.")
    validate({"claims": summary.get("claims")},
             json.loads((ROOT / "schemas/summary.json").read_text()))
    if not summary["claims"]:
        raise ValueError("A summary with claims is required for confirmation.")
    if not isinstance(rfq_id, str) or not rfq_id.strip():
        raise ValueError("Supply --rfq-id to associate confirmation and estimates with an RFQ.")
    requirements, selected = shipment_requirements(extraction, scope)
    return {
        "status": "draft", "rfq_id": rfq_id.strip(), "scope": scope, "reviewer": "",
        "sources": {
            "facts_file": os.path.relpath(Path(facts_path).resolve(), Path(draft_path).parent.resolve()),
            "facts_sha256": facts_hash,
            "summary_file": os.path.relpath(Path(summary_path).resolve(), Path(draft_path).parent.resolve()),
            "summary_sha256": summary_hash,
        },
        "requirements": requirements, "source_requirements": selected,
        "schedule_options": [schedule for schedule in extraction.get('schedules',[]) if schedule.get('scope')==scope and schedule['kind']=='pickup_schedule' and not schedule['needs_review']],
        "requirements_complete": False, "summary_complete": False,
        "claims": [{"claim_id": "claim-" + str(index), "original": claim,
                    "decision": "pending", "replacement": None, "note": ""}
                   for index, claim in enumerate(summary["claims"], start=1)],
        "remaining_issues": list(dict.fromkeys(extraction["issues"] + summary.get("unresolved_issues", []))),
        "issue_notes": "",
    }


def save_confirmation(draft_path, *, overall=False):
    draft_path = Path(draft_path)
    draft, _ = read_record(draft_path)
    sources = draft["sources"]
    original = start_confirmation(
        draft_path.parent / sources["facts_file"], draft_path.parent / sources["summary_file"],
        draft_path, draft["rfq_id"], draft["scope"],
    )
    if sources != original["sources"] or draft["source_requirements"] != original["source_requirements"]:
        raise ValueError("Source files or context changed; start a fresh confirmation draft.")
    reviewer = draft.get("reviewer", "")
    if not isinstance(reviewer, str) or not reviewer.strip():
        raise ValueError("Enter the actual reviewer's name.")
    if draft.get("requirements_complete") is not True or draft.get("summary_complete") is not True:
        raise ValueError("Check requirements and summary completeness against the source before confirming.")
    if not overall and draft.get("remaining_issues") != []:
        raise ValueError("Resolve the listed source issues before confirming the shipment.")
    if not isinstance(draft.get("issue_notes"), str) or not draft["issue_notes"].strip():
        raise ValueError("Explain issue resolutions and the completeness review in issue_notes.")
    if set(draft["requirements"]) != set(FIELDS):
        raise ValueError("Keep all nine structured shipment fields.")
    facts = {fact["id"]: fact for fact in original["source_requirements"]}
    requirements, provenance = {}, {}
    for field, entry in draft["requirements"].items():
        if not isinstance(entry, dict) or set(entry) != {"value", "fact_ids", "note"}:
            raise ValueError(field + ": supply value, fact_ids and note.")
        ids = entry["fact_ids"]
        if not isinstance(ids, list) or any(not isinstance(item, str) or item not in facts for item in ids):
            raise ValueError(field + ": fact_ids must refer to this shipment or package context.")
        basis = requirement_basis(field,entry,facts)
        if not isinstance(entry["note"], str) or (basis == 'user_supplied' and not entry["note"].strip()):
            raise ValueError(field + ": explain normalization or analyst-supplied information in note; it is not extracted evidence.")
        requirements[field] = entry["value"]
        provenance[field] = {**entry, "basis": basis}
    validate_requirements(requirements)
    extraction, _ = load_extraction(draft_path.parent / sources["facts_file"])
    # Checked facts exclude unsupported proposals. Whole-shipment confirmation
    # validates the selected values and their provenance rather than requiring
    # a separate repair decision for every unrelated proposal in the RFQ.
    all_ids = {fact["id"] for fact in supported_facts(extraction)}
    if len(draft["claims"]) != len(original["claims"]):
        raise ValueError("Review every original summary claim exactly once.")
    claims = []
    for entry, expected in zip(draft["claims"], original["claims"]):
        if entry["claim_id"] != expected["claim_id"] or entry["original"] != expected["original"]:
            raise ValueError("Leave claim IDs and original snapshots unchanged.")
        decision = entry.get("decision")
        if decision not in ({'pending','accept','correct','reject'} if overall else {'accept','correct','reject'}):
            raise ValueError(entry["claim_id"] + ": choose accept, correct or reject.")
        if not isinstance(entry.get("note"), str) or (decision in {'correct','reject'} and not entry["note"].strip()):
            raise ValueError(entry["claim_id"] + ": explain the correction or rejection.")
        if decision != "correct" and entry.get("replacement") is not None:
            raise ValueError("Claim replacement is only allowed with decision correct.")
        if decision == "reject":
            continue
        claim = entry["replacement"] if decision == "correct" else entry["original"]
        validate({"claims": [claim]}, json.loads((ROOT / "schemas/summary.json").read_text()))
        if not claim["text"].strip() or not claim["fact_ids"] or not set(claim["fact_ids"]) <= all_ids:
            raise ValueError("Reviewed claims need text and links to the reviewed facts.")
        claims.append(claim)
    if not claims:
        raise ValueError("At least one reviewed summary claim is required.")
    revision_data = {"scope": draft["scope"], "requirements": requirements,
                     "source_requirements": original["source_requirements"]}
    return {
        "status": "confirmed", "rfq_id": draft["rfq_id"], **revision_data,
        "requirements_revision": requirements_revision(draft["scope"], requirements, original["source_requirements"]),
        "summary": {"claims": claims, "facts": supported_facts(extraction)},
        "confirmation": {
            "reviewer": reviewer.strip(), "confirmed_at": datetime.now(ZoneInfo("America/Detroit")).isoformat(),
            "facts_sha256": sources["facts_sha256"], "summary_sha256": sources["summary_sha256"],
            "provenance": provenance, "claim_decisions": draft["claims"], "issue_notes": draft["issue_notes"],
            "mode": 'overall_confirmation' if overall else 'individual_review',
            "unresolved_source_checks": copy.deepcopy(extraction.get('automation', {}).get('exceptions', [])),
            "reading_issues": copy.deepcopy(extraction.get('automation', {}).get('reading_errors', [])),
            "individual_claim_judgments": None,
            "source_notes": original['remaining_issues'],
        },
    }
