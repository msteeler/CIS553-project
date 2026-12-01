import pytest

from rfq.automation import checked_extraction
from rfq.confidence import fact_confidence, review_profile, scope_options, value_anchors
from rfq.confirmation import shipment_requirements


NATIVE = [{'page': 1, 'method': 'native', 'issue': None}]


def fact(field, value, quote, status='found', conditions=()):
    return {'scope': 'shipment_1', 'field': field, 'status': status, 'value': value,
            'conditions': list(conditions), 'evidence': [{'segment_id': 'page-1', 'quote': quote}] if quote else []}


@pytest.mark.parametrize('item, expected', [
    (fact('destination', 'Chicago, IL', 'Deliver to Chicago, IL 60601'), True),
    (fact('destination', 'Chicago, IL', 'Deliver to Chicagoland'), False),
    (fact('weight', {'amount': '1200', 'unit': 'lb'}, 'Total weight 1,200 lbs'), True),
    (fact('weight', {'amount': '1200', 'unit': 'kg'}, 'Total weight 1,200 lbs'), False),
    (fact('weight', {'amount': '120', 'unit': 'lb'}, 'Total weight 1,200 lbs'), False),
    (fact('dimensions', {'values': ['48', '40', '36'], 'unit': 'in', 'axis_order': 'length_width_height'},
          'Crate 48 x 40 x 36 inches'), True),
    (fact('dimensions', {'values': ['48', '40', '30'], 'unit': 'in', 'axis_order': 'length_width_height'},
          'Crate 48 x 40 x 36 inches'), False),
    (fact('pickup_window', {'start': 'December 7', 'end': None}, 'Pickup December 7'), True),
])
def test_value_anchors(item, expected):
    assert value_anchors(item) is expected


def test_evidence_errors_are_low():
    result = fact_confidence(fact('origin', 'Detroit', 'Detroit'), ['Quote mismatch'], NATIVE)

    assert result['level'] == 'low'
    assert 'could not be verified' in result['reason']


@pytest.mark.parametrize('item', [
    fact('origin', None, None, status='missing'),
    fact('origin', 'Detroit', 'Detroit', status='conflict'),
])
def test_missing_or_conflicting_values_are_low(item):
    assert fact_confidence(item, [], NATIVE)['level'] == 'low'


@pytest.mark.parametrize('item', [
    fact('weight', {'amount': '0', 'unit': 'lb'}, '0 lb'),
    fact('pickup_window', {'start': 'next week', 'end': None}, 'next week'),
    fact('pickup_window', {'start': None, 'end': None}, 'TBD'),
])
def test_unusable_measurement_or_date_is_low(item):
    result = fact_confidence(item, [], NATIVE)

    assert result['level'] == 'low'
    assert 'usable measurement or date' in result['reason']


def test_found_fact_without_evidence_is_low():
    assert fact_confidence(fact('origin', 'Detroit', None), [], NATIVE)['level'] == 'low'


def test_value_not_anchored_in_quote_is_medium():
    result = fact_confidence(fact('origin', 'Detroit, MI', 'Ship from the Motor City'), [], NATIVE)

    assert result['level'] == 'medium'
    assert 'meaning check' in result['reason']


@pytest.mark.parametrize('pages', [
    [{'page': 1, 'method': 'ocr', 'issue': None}],
    [{'page': 1, 'method': 'native', 'issue': 'Rotated text'}],
])
def test_ocr_or_reading_issue_is_medium(pages):
    result = fact_confidence(fact('origin', 'Detroit', 'From Detroit'), [], pages)

    assert result['level'] == 'medium'
    assert 'OCR' in result['reason']


def test_conditional_value_is_medium():
    item = fact('origin', 'Detroit', 'From Detroit', conditions=['Alternate site possible'])

    assert fact_confidence(item, [], NATIVE)['level'] == 'medium'


def test_verified_unconditional_value_is_high():
    result = fact_confidence(fact('weight', {'amount': '1200', 'unit': 'lb'}, 'Weight: 1,200 lb'), [], NATIVE)

    assert result == {'level': 'high', 'label': 'High',
                      'reason': 'Source excerpts and value checks passed; no conditions were detected.'}


# review_profile and scope_options: per-shipment readiness shown to the analyst


@pytest.fixture
def results(scenario_extraction):
    return {'facts': scenario_extraction, 'checked': checked_extraction(scenario_extraction)}


def test_profile_requires_extraction_and_checked_facts(scenario_extraction):
    assert review_profile({}) is None
    assert review_profile({'facts': scenario_extraction}) is None
    assert review_profile({'facts': scenario_extraction, 'checked': {'facts': []}}) is None


def test_fully_supported_shipment_is_high_and_ready(results):
    profile = review_profile(results)

    view = profile['views']['shipment_1']
    assert profile['method'] == 'source_support_v1'
    assert profile['can_summarize'] is True
    assert view['blocking_fields'] == []
    assert view['level'] == 'high'
    assert view['fields']['weight']['level'] == 'high'
    assert 'not a calibrated probability' in profile['description']


def test_missing_field_blocks_and_lowers_shipment(scenario_extraction):
    del scenario_extraction['facts'][4]  # weight
    profile = review_profile({'facts': scenario_extraction, 'checked': checked_extraction(scenario_extraction)})

    view = profile['views']['shipment_1']
    assert view['blocking_fields'] == ['weight']
    assert view['fields']['weight']['level'] == 'low'
    assert view['level'] == 'low'


def test_unverified_proposal_is_listed_as_candidate(scenario_extraction):
    scenario_extraction['facts'][0]['evidence'][0]['quote'] = 'Origin: Toledo, OH'
    profile = review_profile({'facts': scenario_extraction, 'checked': checked_extraction(scenario_extraction)})

    origin = profile['views']['shipment_1']['fields']['origin']
    assert origin['state'] == 'missing'
    assert origin['level'] == 'low'
    assert [item['proposal_id'] for item in origin['candidates']] == ['fact-1']
    assert profile['facts']['fact-1']['level'] == 'low'


def test_analyst_value_is_labeled_as_user_input(results):
    requirements, _ = shipment_requirements(results['checked'], 'shipment_1')
    requirements['destination'] = {'value': 'Milwaukee, WI', 'fact_ids': [], 'note': 'Per shipper.'}
    results['confirmation_draft'] = {'scope': 'shipment_1', 'requirements': requirements}

    view = review_profile(results)['views']['shipment_1']

    assert view['fields']['destination']['level'] == 'provided'
    assert view['level'] == 'medium'


def test_delivery_before_pickup_is_flagged(results):
    requirements, _ = shipment_requirements(results['checked'], 'shipment_1')
    requirements['delivery_window'] = {'value': {'start': '2026-11-20', 'end': None}, 'fact_ids': [], 'note': 'x'}
    results['confirmation_draft'] = {'scope': 'shipment_1', 'requirements': requirements}

    view = review_profile(results)['views']['shipment_1']

    assert view['fields']['pickup_window']['state'] == 'clarify'
    assert view['fields']['delivery_window']['reason'] == 'Delivery cannot precede pickup.'
    assert set(view['blocking_fields']) == {'pickup_window', 'delivery_window'}


def test_reading_errors_cap_shipment_at_medium(scenario_extraction):
    scenario_extraction['pages'].append({'page': 2, 'text': '', 'method': 'ocr', 'issue': 'OCR found no text'})
    profile = review_profile({'facts': scenario_extraction, 'checked': checked_extraction(scenario_extraction)})

    assert profile['views']['shipment_1']['level'] == 'medium'
    assert profile['reading_issues'] == ['Page 2: inspect unreadable source text.']


def test_scope_labels_use_destination_and_disambiguate():
    facts = [{'scope': 's1', 'field': 'destination', 'value': 'Chicago, IL'},
             {'scope': 's2', 'field': 'destination', 'value': 'Chicago, IL'},
             {'scope': 's3', 'field': 'origin', 'value': 'Detroit'},
             {'scope': 'package', 'field': 'destination', 'value': 'Ignored'}]

    assert scope_options({'facts': facts}) == [
        {'id': 's1', 'label': 'Chicago, IL · s1'},
        {'id': 's2', 'label': 'Chicago, IL · s2'},
        {'id': 's3', 'label': 's3'}]


def test_scope_falls_back_to_any_scope_then_package():
    assert scope_options({'facts': [{'scope': 'lot_a', 'field': 'cargo', 'value': 'x'}]}) == [{'id': 'lot_a', 'label': 'lot a'}]
    assert scope_options({'facts': [{'scope': 'package', 'field': 'cargo', 'value': 'x'}]}) == [{'id': 'package', 'label': 'package'}]


def test_verified_schedule_defines_scope_label():
    source = {'schedules': [{'scope': 's1', 'needs_review': False, 'document': 'Lot_A.pdf', 'destination': 'Chicago, IL'},
                            {'scope': 's2', 'needs_review': True, 'document': 'Lot_B.pdf', 'destination': None}],
              'facts': []}

    assert scope_options(source) == [{'id': 's1', 'label': 'Lot A — Chicago'}]
