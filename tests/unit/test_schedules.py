import pytest

from rfq.schedules import normalize_rule, schedule_facts, source_schedules


def window_fact(value, quote, field='pickup_window', status='found'):
    return {'scope': 'shipment_1', 'field': field, 'status': status, 'value': value,
            'conditions': [], 'evidence': [{'segment_id': 'page-1', 'quote': quote}]}


def test_rule_text_becomes_rule_field():
    fact = window_fact('Pick-up every Monday', 'Pick up every Monday at the dock.')

    result = normalize_rule(fact)

    assert result['field'] == 'pickup_rule'
    assert result['value'] == 'Pick-up every Monday'
    assert fact['field'] == 'pickup_window'


def test_empty_window_takes_rule_from_timing_quote():
    fact = window_fact({'start': None, 'end': None}, 'Deliver within 10 calendar days of award.', field='delivery_window')

    result = normalize_rule(fact)

    assert result['field'] == 'delivery_rule'
    assert result['value'] == 'Deliver within 10 calendar days of award.'


@pytest.mark.parametrize('fact', [
    window_fact({'start': '2026-12-07', 'end': None}, 'Pickup Monday'),
    window_fact('ASAP', 'Pickup ASAP'),
    window_fact('every Monday', 'Pickup on Fridays'),
    window_fact('every Monday', 'every Monday', status='ambiguous'),
    window_fact({'start': None, 'end': None}, 'Pickup soon'),
    {**window_fact('every Monday', 'every Monday'), 'field': 'origin'},
])
def test_dates_and_unsupported_values_are_unchanged(fact):
    assert normalize_rule(fact) == fact


def schedule_extraction(text, facts=None):
    return {
        'source': 'rfq.pdf',
        'pages': [{'page': 1, 'text': text}],
        'chunks': [{'id': 'chunk-1', 'status': 'completed',
                    'segments': [{'id': 'page-1', 'page': 1, 'start': 0, 'end': len(text), 'text': text}]}],
        'facts': facts if facts is not None else [
            {'chunk_id': 'chunk-1', 'scope': 'shipment_1', 'field': 'destination', 'status': 'found',
             'value': 'Chicago, IL', 'conditions': [], 'evidence': [{'segment_id': 'page-1', 'quote': 'Chicago, IL'}]},
        ],
    }


MONDAYS = 'Pick up on Monday at Chicago, IL.\nDEC 7 2026\nDEC 14 2026\n'


def test_rows_matching_printed_weekday_are_verified_pickup_schedule():
    [schedule] = source_schedules(schedule_extraction(MONDAYS))

    assert schedule['kind'] == 'pickup_schedule'
    assert schedule['needs_review'] is False
    assert schedule['scope'] == 'shipment_1'
    assert schedule['destination'] == 'Chicago, IL'
    assert [row['date'] for row in schedule['dates']] == ['2026-12-07', '2026-12-14']


def test_weekday_mismatch_needs_review():
    text = 'Pick up on Tuesday at Chicago, IL.\nDEC 7 2026\nDEC 14 2026\n'

    [schedule] = source_schedules(schedule_extraction(text))

    assert schedule['kind'] == 'listed_dates'
    assert schedule['needs_review'] is True


def test_invalid_calendar_row_is_reported():
    text = MONDAYS + 'FEB 30 2027\n'

    [schedule] = source_schedules(schedule_extraction(text))

    assert schedule['invalid_rows'] == ['FEB 30 2027']
    assert schedule['needs_review'] is True


def test_unscoped_dates_need_review():
    [schedule] = source_schedules(schedule_extraction(MONDAYS, facts=[]))

    assert schedule['scope'] is None
    assert schedule['needs_review'] is True


def test_single_date_or_non_month_rows_are_ignored():
    assert source_schedules(schedule_extraction('Pick up on Monday\nDEC 7 2026\nABC 8 2026\n')) == []


def test_schedule_fact_quotes_exact_source_rows():
    extraction = schedule_extraction(MONDAYS)
    schedules = source_schedules(extraction)

    [fact] = schedule_facts(extraction, schedules)

    assert fact['field'] == 'pickup_schedule'
    assert fact['value'] == '2026-12-07, 2026-12-14'
    assert fact['evidence'] == [{'segment_id': 'page-1', 'quote': 'DEC 7 2026\nDEC 14 2026'}]
    assert MONDAYS.find(fact['evidence'][0]['quote']) >= 0


def test_schedule_needing_review_produces_no_fact():
    extraction = schedule_extraction(MONDAYS, facts=[])

    assert schedule_facts(extraction, source_schedules(extraction)) == []
