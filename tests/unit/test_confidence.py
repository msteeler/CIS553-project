import pytest

from rfq.confidence import fact_confidence, value_anchors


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
