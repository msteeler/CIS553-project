"""Mechanical checks and automatic evidence binding; no human judgments inferred."""

import copy
import hashlib
import json

from jsonschema import validate

from .checks import check_evidence
from .confirmation import ROOT, FIELDS, listed_pickup_facts, start_confirmation, validate_requirement_value
from .schedules import normalize_rule, source_schedules, schedule_facts


def checked_extraction(extraction, decisions=None):
    """Carry clean proposals forward; require a decision only for detected exceptions."""
    report = check_evidence(extraction)
    if report['errors']:
        raise ValueError('Complete document extraction before continuing.')
    decisions = decisions or {}
    schema = json.loads((ROOT / 'schemas/extraction.json').read_text())
    kept, exceptions, repairs, normalizations = [], [], [], []
    for index, fact in enumerate(extraction['facts'], 1):
        fact_id = 'fact-' + str(index)
        errors = report['fact_checks'][index - 1]['errors']
        if fact['status'] == 'missing':
            continue  # Required fields are checked across the completed package below.
        original = fact
        fact = normalize_rule(fact)
        if fact != original:
            normalizations.append({'fact_id':fact_id,'field':fact['field'],'value':fact['value']})
        problem = bool(errors) or fact['status'] != 'found' or fact['value'] is None or (isinstance(fact['value'],str) and not fact['value'].strip())
        if not problem and fact['field'] in {'pickup_rule','delivery_rule'} and not isinstance(fact['value'],str):
            problem, errors = True, ['A timing rule must retain the source wording.']
        if not problem and fact['field'] in {'weight','dimensions','pickup_window','delivery_window'}:
            try: validate_requirement_value(fact['field'],fact['value'])
            except (ValueError,TypeError,KeyError):
                problem = True
                errors = ['Check the measurement, units or dates against the source.']
        if not problem:
            kept.append(copy.deepcopy(fact))
            continue
        decision = decisions.get(fact_id, {})
        choice, note = decision.get('decision'), decision.get('note', '')
        if choice not in {'correct', 'reject'} or not isinstance(note, str) or not note.strip():
            exceptions.append({'fact_id': fact_id, 'field': fact['field'], 'errors': errors or [fact['status']]})
            continue
        if choice == 'correct':
            replacement = decision.get('replacement')
            if not isinstance(replacement, dict) or not replacement or not set(replacement) <= {'scope','field','status','value','conditions','evidence'}:
                raise ValueError(fact_id + ': supply the corrected fact fields.')
            corrected = {**copy.deepcopy(fact), **replacement}
            validate({'facts': [{k:v for k,v in corrected.items() if k != 'chunk_id'}], 'issues': []}, schema)
            probe = {**extraction, 'facts': [corrected]}
            if corrected['status'] != 'found' or check_evidence(probe)['facts_flagged']:
                raise ValueError(fact_id + ': the correction still has evidence errors.')
            if isinstance(corrected['value'],str) and not corrected['value'].strip():
                raise ValueError(fact_id + ': supply a nonempty corrected value.')
            if corrected['field'] in {'pickup_rule','delivery_rule'} and not isinstance(corrected['value'],str):
                raise ValueError(fact_id + ': a timing rule must retain the source wording.')
            if corrected['field'] in {'weight','dimensions','pickup_window','delivery_window'}:
                try: validate_requirement_value(corrected['field'],corrected['value'])
                except (ValueError,TypeError,KeyError):
                    raise ValueError(fact_id + ': check the corrected measurements or dates.') from None
            kept.append(corrected)
        repairs.append({'fact_id': fact_id, 'decision': choice, 'note': note})
    schedules = source_schedules({**extraction, 'facts': kept})
    kept.extend(schedule_facts(extraction,schedules))
    reading = [f"Page {page['page']}: inspect unreadable source text." for page in extraction['pages'] if page.get('issue') or not page.get('text')]
    result = {**copy.deepcopy(extraction), 'status': 'machine_checked', 'facts': kept, 'schedules':schedules,
              'automation': {'method': 'schema_and_exact_evidence_checks', 'human_reviewed': False,
                             'exceptions': exceptions, 'reading_errors': reading, 'repairs': repairs,
                             'check_version':2,'normalizations':normalizations}}
    result['automation']['original_payload_sha256'] = hashlib.sha256(json.dumps(extraction,sort_keys=True).encode()).hexdigest()
    return result


def shipment_scopes(facts):
    scopes = sorted({fact['scope'] for fact in facts if fact['scope'] != 'package'})
    return scopes or (['package'] if facts else [])


def choose_scope(facts, requested=None):
    scopes = shipment_scopes(facts)
    if len(scopes) == 1 and requested in {None, '', 'package'}:
        return scopes[0]
    if requested in scopes:
        return requested
    raise ValueError('Select which shipment to estimate; distinct shipments are kept separate.')


def blank(value):
    if value is None or value == '':
        return True
    if isinstance(value, dict):
        if 'amount' in value: return value['amount'] == ''
        if 'values' in value: return not any(value['values'])
        if 'start' in value: return not value['start'] and not value['end']
    return False


def assisted_draft(facts_path, summary_path, draft_path, rfq_id, edits=None):
    """Repair technical links and prefill source values, preserving real user edits."""
    edits = edits or {}
    facts = json.loads(facts_path.read_text())
    scope = choose_scope(facts['facts'], edits.get('scope'))
    fresh = start_confirmation(facts_path, summary_path, draft_path, rfq_id, scope)
    original_scope = edits.get('scope')
    old_template = start_confirmation(facts_path,summary_path,draft_path,rfq_id,original_scope) if original_scope and original_scope != scope and original_scope in {fact['scope'] for fact in facts['facts']} else fresh
    source_values = {field:copy.deepcopy(entry['value']) for field,entry in fresh['requirements'].items()}
    saved = edits.get('requirements', {})
    source_facts = fresh['source_requirements']
    inputs, overrides, repairs = [], [], []
    for field in FIELDS:
        baseline = fresh['requirements'][field]
        supplied = saved.get(field)
        if not isinstance(supplied, dict) or blank(supplied.get('value')):
            continue
        value = copy.deepcopy(supplied['value'])
        if field == 'special_requirements':
            old_value = old_template['requirements'][field]['value']
            if (isinstance(value,dict) and set(value) == {'values','unit','axis_order'}) or value == old_value:
                if value != baseline['value']: repairs.append(field)
                continue
        if field == 'dimensions' and isinstance(value, dict) and blank({'values':value.get('values',[])}):
            continue
        # Bind exact matches automatically; arbitrary UI IDs never enter the provenance graph.
        matches = [fact['id'] for fact in source_facts if fact['field'] == field and fact['value'] == value]
        if field == 'pickup_window' and not matches:
            matches = listed_pickup_facts(value, source_facts)
        if value == baseline['value']:
            continue
        note = supplied.get('note', '')
        fresh['requirements'][field] = {'value': value, 'fact_ids': matches,
            'note': note.strip() if isinstance(note,str) and note.strip() else 'Selected from the source requirements.' if matches else 'User-supplied value from the shipment form; not extracted as this value.'}
        if not matches:
            inputs.append(field)
            if baseline['value'] is not None and (field in {'origin','destination','cargo','weight','special_requirements'} or (field == 'dimensions' and isinstance(baseline['value'],dict) and (not isinstance(value,dict) or value.get('values') != baseline['value']['values']))):
                overrides.append({'field':field, 'source_value':baseline['value'], 'user_value':value})
    if original_scope and original_scope != scope: repairs.append('shipment scope')
    fresh['workflow'] = {'mode':'overall_confirmation', 'user_input_fields':inputs, 'source_overrides':overrides,
                         'input_basis':'custom_scenario' if overrides else 'source_with_user_details', 'technical_repairs':repairs,
                         'source_values':source_values}
    # Source warnings remain visible as context; final field validation determines readiness.
    fresh['remaining_issues'] = list(fresh['remaining_issues'])
    fresh['issue_notes'] = edits.get('issue_notes','') if isinstance(edits.get('issue_notes',''),str) else ''
    return fresh
