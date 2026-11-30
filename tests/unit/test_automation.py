import copy
import hashlib
import json

import pytest

from rfq.automation import assisted_draft, blank, checked_extraction, choose_scope, shipment_scopes


def scenario_fact(field, value, quote, scope='shipment_1', status='found'):
    return {'chunk_id': 'chunk-1', 'scope': scope, 'field': field, 'status': status, 'value': value,
            'conditions': [], 'evidence': [{'segment_id': 'page-1', 'quote': quote}] if quote else []}


def by_field(result):
    return {fact['field']: fact for fact in result['facts']}


# checked_extraction: which proposals pass automatically and which need a person

def test_clean_extraction_passes_without_human_review(scenario_extraction):
    result = checked_extraction(scenario_extraction)

    assert result['status'] == 'machine_checked'
    assert len(result['facts']) == len(scenario_extraction['facts'])
    assert result['automation']['human_reviewed'] is False
    assert result['automation']['exceptions'] == []
    assert result['automation']['reading_errors'] == []


def test_input_is_not_modified_and_payload_hash_recorded(scenario_extraction):
    before = copy.deepcopy(scenario_extraction)

    result = checked_extraction(scenario_extraction)

    assert scenario_extraction == before
    expected = hashlib.sha256(json.dumps(before, sort_keys=True).encode()).hexdigest()
    assert result['automation']['original_payload_sha256'] == expected


def test_incomplete_extraction_is_refused(scenario_extraction):
    scenario_extraction['chunks'][0]['status'] = 'failed'

    with pytest.raises(ValueError, match='Complete document extraction'):
        checked_extraction(scenario_extraction)


def test_missing_fact_is_dropped_without_exception(scenario_extraction):
    scenario_extraction['facts'].append(scenario_fact('equipment', None, None, status='missing'))

    result = checked_extraction(scenario_extraction)

    assert 'equipment' not in by_field(result)
    assert result['automation']['exceptions'] == []


def test_unverified_quote_becomes_exception_and_is_excluded(scenario_extraction):
    scenario_extraction['facts'][0]['evidence'][0]['quote'] = 'Origin: Toledo, OH'

    result = checked_extraction(scenario_extraction)

    assert 'origin' not in by_field(result)
    [exception] = result['automation']['exceptions']
    assert exception['fact_id'] == 'fact-1'
    assert 'not an exact source excerpt' in exception['errors'][0]


@pytest.mark.parametrize('index, value', [
    (4, {'amount': '0', 'unit': 'lb'}),
    (5, {'values': ['48', '-40', '36'], 'unit': 'in', 'axis_order': 'length_width_height'}),
    (6, {'start': '2026-12-05', 'end': '2026-12-01'}),
    (7, {'start': 'next week', 'end': None}),
])
def test_unusable_measurement_or_date_becomes_exception(scenario_extraction, index, value):
    scenario_extraction['facts'][index]['value'] = value

    result = checked_extraction(scenario_extraction)

    [exception] = result['automation']['exceptions']
    assert exception['fact_id'] == 'fact-' + str(index + 1)
    assert exception['errors'] == ['Check the measurement, units or dates against the source.']


@pytest.mark.parametrize('status, value', [('ambiguous', 'Detroit, MI'), ('found', '   '), ('found', None)])
def test_ambiguous_or_empty_value_becomes_exception(scenario_extraction, status, value):
    scenario_extraction['facts'][0].update(status=status, value=value)

    result = checked_extraction(scenario_extraction)

    assert [item['fact_id'] for item in result['automation']['exceptions']] == ['fact-1']


def test_rejection_with_note_resolves_exception(scenario_extraction):
    scenario_extraction['facts'][0]['evidence'][0]['quote'] = 'Origin: Toledo, OH'

    result = checked_extraction(scenario_extraction, {'fact-1': {'decision': 'reject', 'note': 'Not in source.'}})

    assert result['automation']['exceptions'] == []
    assert result['automation']['repairs'] == [{'fact_id': 'fact-1', 'decision': 'reject', 'note': 'Not in source.'}]
    assert 'origin' not in by_field(result)


@pytest.mark.parametrize('decision', [
    {'decision': 'reject', 'note': ''},
    {'decision': 'accept', 'note': 'Looks fine.'},
    {},
])
def test_exception_stays_open_without_valid_decision(scenario_extraction, decision):
    scenario_extraction['facts'][0]['evidence'][0]['quote'] = 'Origin: Toledo, OH'

    result = checked_extraction(scenario_extraction, {'fact-1': decision})

    assert [item['fact_id'] for item in result['automation']['exceptions']] == ['fact-1']
    assert result['automation']['repairs'] == []


def test_valid_correction_is_kept(scenario_extraction):
    scenario_extraction['facts'][4]['value'] = {'amount': '0', 'unit': 'lb'}
    decision = {'decision': 'correct', 'note': 'Misread.', 'replacement': {'value': {'amount': '1200', 'unit': 'lb'}}}

    result = checked_extraction(scenario_extraction, {'fact-5': decision})

    assert by_field(result)['weight']['value'] == {'amount': '1200', 'unit': 'lb'}
    assert result['automation']['exceptions'] == []
    assert result['automation']['repairs'][0]['decision'] == 'correct'


@pytest.mark.parametrize('replacement, message', [
    (None, 'supply the corrected fact fields'),
    ({'chunk_id': 'chunk-2'}, 'supply the corrected fact fields'),
    ({'evidence': [{'segment_id': 'page-1', 'quote': 'Weight: 9,999 lb'}]}, 'still has evidence errors'),
    ({'status': 'ambiguous'}, 'still has evidence errors'),
    ({'value': {'amount': '-5', 'unit': 'lb'}}, 'check the corrected measurements'),
])
def test_invalid_correction_is_refused(scenario_extraction, replacement, message):
    scenario_extraction['facts'][4]['value'] = {'amount': '0', 'unit': 'lb'}
    decision = {'decision': 'correct', 'note': 'Fix.', 'replacement': replacement}

    with pytest.raises(ValueError, match='fact-5: .*' + message):
        checked_extraction(scenario_extraction, {'fact-5': decision})


def test_correction_to_blank_text_is_refused(scenario_extraction):
    scenario_extraction['facts'][0]['evidence'][0]['quote'] = 'Origin: Toledo, OH'
    decision = {'decision': 'correct', 'note': 'Fix.',
                'replacement': {'value': ' ', 'evidence': [{'segment_id': 'page-1', 'quote': 'Origin: Detroit, MI'}]}}

    with pytest.raises(ValueError, match='nonempty corrected value'):
        checked_extraction(scenario_extraction, {'fact-1': decision})


def test_date_text_without_timing_rule_is_not_normalized(scenario_extraction):
    scenario_extraction['facts'][6]['value'] = 'Pickup: 2026-12-01 to 2026-12-02'

    result = checked_extraction(scenario_extraction)

    assert result['automation']['normalizations'] == []
    assert [item['fact_id'] for item in result['automation']['exceptions']] == ['fact-7']


def test_recurring_pickup_rule_is_recorded_as_normalization():
    text = 'Pickup every Monday'
    extraction = {
        'source': 'rfq.pdf', 'status': 'needs_review',
        'pages': [{'page': 1, 'text': text, 'method': 'native', 'issue': None}],
        'chunks': [{'id': 'chunk-1', 'status': 'completed',
                    'segments': [{'id': 'page-1', 'page': 1, 'start': 0, 'end': len(text), 'text': text}]}],
        'facts': [scenario_fact('pickup_window', 'Pickup every Monday', 'Pickup every Monday')], 'issues': [],
    }

    result = checked_extraction(extraction)

    assert result['automation']['normalizations'] == [
        {'fact_id': 'fact-1', 'field': 'pickup_rule', 'value': 'Pickup every Monday'}]
    assert result['facts'][0]['field'] == 'pickup_rule'


def test_unreadable_page_is_reported(scenario_extraction):
    scenario_extraction['pages'].append({'page': 2, 'text': '', 'method': 'ocr', 'issue': 'OCR found no text'})

    result = checked_extraction(scenario_extraction)

    assert result['automation']['reading_errors'] == ['Page 2: inspect unreadable source text.']


# Scope helpers

def test_shipment_scopes_ignore_package_context():
    facts = [{'scope': 'package'}, {'scope': 'shipment_2'}, {'scope': 'shipment_1'}, {'scope': 'shipment_1'}]

    assert shipment_scopes(facts) == ['shipment_1', 'shipment_2']
    assert shipment_scopes([{'scope': 'package'}]) == ['package']
    assert shipment_scopes([]) == []


def test_single_scope_is_chosen_automatically():
    assert choose_scope([{'scope': 'shipment_1'}]) == 'shipment_1'
    assert choose_scope([{'scope': 'shipment_1'}], 'package') == 'shipment_1'


def test_multiple_scopes_require_explicit_choice():
    facts = [{'scope': 'shipment_1'}, {'scope': 'shipment_2'}]

    assert choose_scope(facts, 'shipment_2') == 'shipment_2'
    with pytest.raises(ValueError, match='Select which shipment'):
        choose_scope(facts)
    with pytest.raises(ValueError, match='Select which shipment'):
        choose_scope(facts, 'shipment_3')


@pytest.mark.parametrize('value, expected', [
    (None, True), ('', True), ('x', False),
    ({'amount': '', 'unit': 'lb'}, True), ({'amount': '5', 'unit': 'lb'}, False),
    ({'values': ['', '', '']}, True), ({'values': ['1', '', '']}, False),
    ({'start': None, 'end': ''}, True), ({'start': '2026-12-01', 'end': None}, False),
    ([], False),
])
def test_blank(value, expected):
    assert blank(value) is expected


# assisted_draft: prefill from source and keep user input distinguishable

@pytest.fixture
def analysis(tmp_path, scenario_extraction, write_analysis):
    facts_path, summary_path = write_analysis(tmp_path, scenario_extraction)
    return facts_path, summary_path, tmp_path / 'draft.json'


def test_draft_prefills_every_field_from_source(analysis):
    draft = assisted_draft(*analysis, 'rfq-1')

    values = {field: entry['value'] for field, entry in draft['requirements'].items()}
    assert values['origin'] == 'Detroit, MI'
    assert values['transportation'] == 'FTL'
    assert values['special_requirements'] == ['Liftgate required at delivery']
    assert all(entry['fact_ids'] for entry in draft['requirements'].values())
    assert draft['workflow']['user_input_fields'] == []
    assert draft['workflow']['input_basis'] == 'source_with_user_details'


def test_unchanged_or_blank_edits_are_ignored(analysis):
    edits = {'requirements': {'origin': {'value': 'Detroit, MI', 'note': ''},
                              'cargo': {'value': '', 'note': ''},
                              'weight': {'value': {'amount': '', 'unit': 'lb'}, 'note': ''}}}

    draft = assisted_draft(*analysis, 'rfq-1', edits)

    assert draft['workflow']['user_input_fields'] == []
    assert draft['requirements']['cargo']['value'] == 'Machine parts'


def test_user_override_of_source_value_is_flagged(analysis):
    edits = {'requirements': {'destination': {'value': 'Milwaukee, WI', 'note': ''}}}

    draft = assisted_draft(*analysis, 'rfq-1', edits)

    entry = draft['requirements']['destination']
    assert entry['value'] == 'Milwaukee, WI'
    assert entry['fact_ids'] == []
    assert entry['note'].startswith('User-supplied value')
    assert draft['workflow']['user_input_fields'] == ['destination']
    assert draft['workflow']['source_overrides'] == [
        {'field': 'destination', 'source_value': 'Chicago, IL', 'user_value': 'Milwaukee, WI'}]
    assert draft['workflow']['input_basis'] == 'custom_scenario'
    assert draft['workflow']['source_values']['destination'] == 'Chicago, IL'


def test_filling_a_missing_field_is_input_not_override(tmp_path, scenario_extraction, write_analysis):
    del scenario_extraction['facts'][3]  # transportation
    paths = write_analysis(tmp_path, scenario_extraction)

    draft = assisted_draft(*paths, tmp_path / 'draft.json', 'rfq-1',
                           {'requirements': {'transportation': {'value': 'LTL', 'note': 'Per shipper call.'}}})

    assert draft['requirements']['transportation'] == {'value': 'LTL', 'fact_ids': [], 'note': 'Per shipper call.'}
    assert draft['workflow']['user_input_fields'] == ['transportation']
    assert draft['workflow']['source_overrides'] == []
    assert draft['workflow']['input_basis'] == 'source_with_user_details'


def test_issue_notes_must_be_text(analysis):
    assert assisted_draft(*analysis, 'rfq-1', {'issue_notes': 'Checked.'})['issue_notes'] == 'Checked.'
    assert assisted_draft(*analysis, 'rfq-1', {'issue_notes': 42})['issue_notes'] == ''


def test_multiple_shipments_require_scope(tmp_path, scenario_extraction, write_analysis):
    scenario_extraction['facts'].append({**scenario_extraction['facts'][1], 'scope': 'shipment_2'})
    paths = write_analysis(tmp_path, scenario_extraction)

    with pytest.raises(ValueError, match='Select which shipment'):
        assisted_draft(*paths, tmp_path / 'draft.json', 'rfq-1')
    assert assisted_draft(*paths, tmp_path / 'draft.json', 'rfq-1', {'scope': 'shipment_2'})['scope'] == 'shipment_2'
