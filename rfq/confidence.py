"""Uncalibrated source-support levels, kept separate from approval and readiness."""

import json
import re
from decimal import Decimal

from .checks import check_evidence
from .confirmation import FIELDS, requirement_basis, shipment_requirements, supported_facts, validate_delivery_order, validate_requirement_value
from .review_priority import requirement_priority


def confidence(level, reason):
    return {'level': level, 'label': {'high': 'High', 'medium': 'Medium', 'low': 'Low', 'provided': 'Your input'}[level], 'reason': reason}


def value_anchors(fact):
    def words(value):
        return ' '.join(re.findall(r'\w+', re.sub(r'(?<=\d),(?=\d)', '', str(value)).casefold()))
    excerpts = ' '.join(item['quote'] for item in fact['evidence'])
    text = ' ' + words(excerpts) + ' '
    value = fact['value']
    if isinstance(value, dict):
        parts = value.get('values', [value['amount']] if 'amount' in value else [item for item in value.values() if item])
        if 'amount' in value or 'values' in value:
            numbers = {Decimal(number.replace(',', '')) for number in re.findall(r'(?<![\w.])\d[\d,]*(?:\.\d+)?(?![\w.])', excerpts)}
            units = {'lb': ['lb', 'lbs', 'pound', 'pounds'], 'kg': ['kg', 'kilogram', 'kilograms'],
                     'in': ['in', 'inch', 'inches'], 'ft': ['ft', 'foot', 'feet'], 'cm': ['cm', 'centimeter', 'centimeters'], 'm': ['m', 'meter', 'meters']}
            return all(Decimal(str(part)) in numbers for part in parts) and any(' ' + unit + ' ' in text for unit in units.get(value.get('unit'), []))
    else:
        parts = [value]
    return bool(parts) and all(' ' + words(part) + ' ' in text for part in parts)


def fact_confidence(fact, errors, pages):
    if errors:
        return confidence('low', 'The extracted quotation could not be verified against its source location.')
    if fact.get('status') != 'found' or fact.get('value') is None:
        return confidence('low', 'The source value is missing, ambiguous or conflicting.')
    if fact['field'] in {'weight', 'dimensions', 'pickup_window', 'delivery_window'}:
        try:
            validate_requirement_value(fact['field'], fact['value'])
        except (ValueError, TypeError, KeyError):
            return confidence('low', 'Source wording is available, but a usable measurement or date was not extracted.')
    if not fact.get('evidence'):
        return confidence('low', 'No supporting source excerpt is available.')
    if not value_anchors(fact):
        return confidence('medium', 'The excerpt matches, but the interpreted or normalized value needs a meaning check.')
    if any(page.get('issue') or page.get('method') not in {'native', 'manual'} for page in pages):
        return confidence('medium', 'The supporting page used OCR or has a reading warning.')
    if fact.get('conditions'):
        return confidence('medium', 'The source value has conditions or describes an alternative.')
    return confidence('high', 'Source excerpts and value checks passed; no conditions were detected.')


def scope_options(source):
    schedules = [item for item in source.get('schedules', []) if item.get('scope') and not item['needs_review']]
    if schedules:
        return list({item['scope']: {'id': item['scope'], 'label': item['document'].removesuffix('.pdf').replace('_', ' ') + ' — ' + (item.get('destination') or 'Shipment').split(',')[0]}
                     for item in schedules}.values())
    facts = source.get('facts', [])
    scopes = list(dict.fromkeys(fact['scope'] for fact in facts if fact['scope'] != 'package' and fact['field'] in {'origin', 'destination'}))
    if not scopes:
        scopes = list(dict.fromkeys(fact['scope'] for fact in facts if fact['scope'] != 'package')) or ['package']
    result = []
    for scope in scopes:
        destination = next((fact['value'] for fact in facts if fact['scope'] == scope and fact['field'] == 'destination' and isinstance(fact['value'], str)), None)
        result.append({'id': scope, 'label': destination or scope.replace('_', ' ')})
    # The scope remains explicit even when two proposals name the same destination.
    labels = [item['label'] for item in result]
    for item in result:
        if labels.count(item['label']) > 1:
            item['label'] += ' · ' + item['id'].replace('_', ' ')
    return result


def review_profile(results):
    original = results.get('facts')
    source = results.get('checked') or results.get('reviewed')
    if not original or not source or not source.get('facts'):
        return None
    report, checked_report = check_evidence(original), check_evidence(source)
    chunks = {chunk['id']: chunk for chunk in original['chunks']}
    def page_context(fact):
        ids = {entry['segment_id'] for entry in fact.get('evidence', [])}
        numbers = {entry['page'] for entry in chunks.get(fact.get('chunk_id'), {}).get('segments', []) if entry['id'] in ids}
        return [page for page in original['pages'] if page['page'] in numbers]
    raw_levels = {item['fact_id']: fact_confidence(fact, item['errors'], page_context(fact))
                  for fact, item in zip(original['facts'], report['fact_checks'])}
    checked_levels = {item['fact_id']: fact_confidence(fact, item['errors'], page_context(fact))
                      for fact, item in zip(source['facts'], checked_report['fact_checks'])}
    unresolved = {item['fact_id'] for item in source.get('automation', {}).get('exceptions', [])}
    proposals = [{**fact, 'proposal_id': 'fact-' + str(index), 'confidence': raw_levels['fact-' + str(index)]}
                 for index, fact in enumerate(original['facts'], 1) if 'fact-' + str(index) in unresolved]
    options, views = scope_options(source), {}
    draft = results.get('confirmation_draft', {})
    for option in options:
        scope = option['id']
        requirements, facts = shipment_requirements(source, scope)
        by_id = {fact['id']: fact for fact in facts}
        if draft.get('scope') == scope:
            requirements = draft['requirements']
        fields = {}
        for field in FIELDS:
            entry = requirements[field]
            priority = requirement_priority(field, entry, by_id)
            exact = [fact for fact in facts if fact['scope'] == scope and fact['field'] == field]
            candidates = exact or [fact for fact in facts if fact['scope'] == 'package' and fact['field'] == field]
            if field == 'special_requirements':
                candidates = [fact for fact in facts if fact['id'] in entry['fact_ids']]
            candidates = [{**fact, 'confidence': checked_levels[fact['id']]} for fact in candidates]
            relevant = {field} if field != 'special_requirements' else {'equipment', 'temperature', 'hazmat', 'handling', 'responsibility', 'other_requirement', 'special_requirements'}
            candidates.extend(fact for fact in proposals if fact['scope'] in {scope, 'package'} and fact['field'] in relevant)
            state = priority['state']
            if state in {'missing', 'clarify'}:
                unique = {json.dumps(fact['value'], sort_keys=True) for fact in candidates if fact['value'] is not None}
                reason = 'Choose the applicable source value; alternatives are listed.' if len(unique) > 1 else priority['reason']
                level = confidence('low', reason)
            elif requirement_basis(field, entry, by_id) == 'user_supplied':
                level = confidence('provided', 'Entered or normalized by the analyst; this is not an extracted source value.')
            else:
                linked = [checked_levels[item] for item in entry['fact_ids'] if item in checked_levels]
                level = min(linked, key=lambda item: {'low': 0, 'medium': 1, 'high': 2}[item['level']]) if linked else confidence('medium', 'Check whether additional source requirements apply.')
                if any(fact.get('proposal_id') for fact in candidates):
                    level = confidence('low', 'Some related source proposals are unverified. Inspect them if they affect this shipment.')
            context_fields = {'pickup_window': {'pickup_rule', 'pickup_schedule'}, 'delivery_window': {'delivery_rule'}}.get(field, set())
            context = [fact for fact in facts if fact['field'] in context_fields]
            fields[field] = {**level, 'entry': entry, 'state': state, 'candidates': candidates, 'context': context}
        windows = ['pickup_window', 'delivery_window']
        if all(fields[field]['state'] == 'ready' for field in windows):
            try:
                validate_delivery_order(*(validate_requirement_value(field, fields[field]['entry']['value']) for field in windows))
            except ValueError:
                for field in windows:
                    fields[field].update(**confidence('low', 'Delivery cannot precede pickup.'), state='clarify')
        counts = {level: sum(item['level'] == level for item in fields.values()) for level in ['high', 'medium', 'low', 'provided']}
        overall = 'low' if counts['low'] else 'medium' if counts['medium'] or counts['provided'] else 'high'
        if source.get('automation', {}).get('reading_errors') and overall == 'high':
            overall = 'medium'
        views[scope] = {'fields': fields, 'counts': counts, 'level': overall,
                        'blocking_fields': [field for field, item in fields.items() if item['state'] != 'ready']}
    return {'method': 'source_support_v1', 'scope_options': options, 'views': views, 'facts': raw_levels,
            'can_summarize': bool(supported_facts(source)) and not checked_report['errors'],
            'reading_issues': source.get('automation', {}).get('reading_errors', []),
            'description': 'Rule-based source support, not a calibrated probability of correctness. High does not mean human-approved.'}
