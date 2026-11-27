"""Transparent review priorities, separate from model confidence and approval."""

import json
from pathlib import Path

from jsonschema import Draft202012Validator

from .confirmation import requirement_basis, validate_delivery_order, validate_requirement_value


CRITICAL = {
    'origin', 'destination', 'cargo', 'quantity', 'weight', 'dimensions',
    'pickup_window', 'delivery_window', 'transportation', 'equipment',
    'temperature', 'hazmat', 'handling', 'special_requirements',
}
CONTEXT = {'background', 'history', 'purpose', 'contact', 'contact_information'}
SCHEMA = json.loads((Path(__file__).resolve().parents[1] / 'schemas/shipment.json').read_text())


def relevance(field):
    if field in CRITICAL:
        return {'level': 'critical', 'label': 'Critical', 'reason': 'Affects routing, capacity, price or transport eligibility.'}
    if field in CONTEXT:
        return {'level': 'context', 'label': 'Context', 'reason': 'Background information; verify it without treating it as a shipment requirement.'}
    return {'level': 'important', 'label': 'Important', 'reason': 'May impose an operational, contractual or submission condition.'}


def requirement_priority(field, entry, facts):
    result = {**relevance(field), 'state': 'ready', 'reason': 'Value supplied; check it against the source.'}
    if not isinstance(entry, dict):
        return {**result, 'state': 'missing', 'reason': 'Supply this shipment field.'}
    if set(entry) != {'value', 'fact_ids', 'note'}:
        return {**result, 'state': 'clarify', 'reason': 'Restore the value, source links and provenance note.'}
    value = entry.get('value')
    if value is None or value == '' or (field.endswith('_window') and isinstance(value, dict) and not any(value.values())):
        return {**result, 'state': 'missing', 'reason': 'Not specified. Obtain the value; do not guess.'}
    if field == 'dimensions' and isinstance(value, dict) and value.get('axis_order') == 'unspecified':
        return {**result, 'state': 'clarify', 'reason': 'Confirm which measurements are length, width and height.'}
    validator = Draft202012Validator({**SCHEMA['properties'][field], '$defs': SCHEMA['$defs']})
    if next(validator.iter_errors(value), None):
        return {**result, 'state': 'clarify', 'reason': 'Select a permitted service.' if field == 'transportation' else 'Complete this value with valid units and structure.'}
    try:
        validate_requirement_value(field, value)
    except (ValueError, TypeError):
        return {**result, 'state': 'clarify', 'reason': 'Check positive measurements and valid, ordered dates.'}
    ids = entry.get('fact_ids', [])
    if not isinstance(ids, list) or any(not isinstance(item, str) or item not in facts for item in ids):
        return {**result, 'state': 'clarify', 'reason': 'Evidence links must belong to this shipment or its package.'}
    if requirement_basis(field,entry,facts) == 'user_supplied' and not (isinstance(entry.get('note'), str) and entry['note'].strip()):
        result.update(state='provenance', reason='Confirm the linked conditions or record where the supplied/normalized value came from.')
    return result


def priorities(results):
    draft = results.get('review_draft', {})
    fact_items = {}
    for entry in draft.get('facts', []):
        fact = entry.get('original', {})
        value = fact.get('value')
        problem = bool(entry.get('check_errors')) or fact.get('status') != 'found' or value is None or (isinstance(value, str) and not value.strip())
        fact_items[entry['fact_id']] = {**relevance(fact.get('field')), 'needs_attention': problem}
    confirmation = results.get('confirmation_draft', {})
    facts = {fact['id']: fact for fact in confirmation.get('source_requirements', [])}
    values = confirmation.get('requirements') if isinstance(confirmation.get('requirements'), dict) else {}
    requirements = {field: requirement_priority(field, values.get(field), facts)
                    for field in SCHEMA['required']} if confirmation else {}
    date_fields = ['pickup_window', 'delivery_window']
    if requirements and all(requirements[field]['state'] not in {'missing', 'clarify'} for field in date_fields):
        try:
            validate_delivery_order(*(validate_requirement_value(field, values[field]['value']) for field in date_fields))
        except ValueError:
            for field in date_fields:
                requirements[field].update(state='clarify', reason='Delivery cannot precede pickup.')
    return {'facts': fact_items, 'requirements': requirements,
            'method': 'Field-based rules for review order. Relevance is not confidence or factual correctness.'}
