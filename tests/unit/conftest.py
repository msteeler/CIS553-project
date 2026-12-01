import pytest


@pytest.fixture
def shipment():
    return {
        "origin": "Detroit, MI",
        "destination": "Chicago, IL",
        "cargo": "Machine parts",
        "transportation": "FTL",
        "weight": {"amount": "1200", "unit": "lb"},
        "dimensions": {
            "values": ["48", "40", "36"],
            "unit": "in",
            "axis_order": "length_width_height",
        },
        "pickup_window": {"start": "2026-12-01", "end": "2026-12-02"},
        "delivery_window": {"start": "2026-12-03", "end": "2026-12-05"},
        "special_requirements": [],
    }


SCENARIO_TEXT = (
    'Origin: Detroit, MI\n'
    'Destination: Chicago, IL\n'
    'Cargo: Machine parts\n'
    'Service: FTL\n'
    'Weight: 1,200 lb\n'
    'Dimensions: 48 x 40 x 36 in\n'
    'Pickup: 2026-12-01 to 2026-12-02\n'
    'Delivery: 2026-12-03 to 2026-12-05\n'
    'Liftgate required at delivery'
)
SCENARIO_FACTS = [
    ('origin', 'Detroit, MI', 'Origin: Detroit, MI'),
    ('destination', 'Chicago, IL', 'Destination: Chicago, IL'),
    ('cargo', 'Machine parts', 'Cargo: Machine parts'),
    ('transportation', 'FTL', 'Service: FTL'),
    ('weight', {'amount': '1200', 'unit': 'lb'}, 'Weight: 1,200 lb'),
    ('dimensions', {'values': ['48', '40', '36'], 'unit': 'in', 'axis_order': 'length_width_height'},
     'Dimensions: 48 x 40 x 36 in'),
    ('pickup_window', {'start': '2026-12-01', 'end': '2026-12-02'}, 'Pickup: 2026-12-01 to 2026-12-02'),
    ('delivery_window', {'start': '2026-12-03', 'end': '2026-12-05'}, 'Delivery: 2026-12-03 to 2026-12-05'),
    ('handling', 'Liftgate required at delivery', 'Liftgate required at delivery'),
]


def scenario_fact(field, value, quote, scope='shipment_1', status='found'):
    return {'chunk_id': 'chunk-1', 'scope': scope, 'field': field, 'status': status, 'value': value,
            'conditions': [], 'evidence': [{'segment_id': 'page-1', 'quote': quote}] if quote else []}


@pytest.fixture
def scenario_extraction():
    """A completed one-page extraction with every shipment field supported by an exact quote."""
    return {
        'source': 'rfq-1.pdf',
        'status': 'needs_review',
        'pages': [{'page': 1, 'text': SCENARIO_TEXT, 'method': 'native', 'issue': None}],
        'chunks': [{'id': 'chunk-1', 'status': 'completed',
                    'segments': [{'id': 'page-1', 'page': 1, 'start': 0, 'end': len(SCENARIO_TEXT),
                                  'text': SCENARIO_TEXT}]}],
        'facts': [scenario_fact(*item) for item in SCENARIO_FACTS],
        'issues': [],
    }


@pytest.fixture
def write_analysis():
    """Save a machine-checked extraction and a matching summary, as the workflow does."""
    from hashlib import sha256
    import json

    from rfq.automation import checked_extraction
    from rfq.confirmation import supported_facts

    def write(directory, extraction):
        checked = checked_extraction(extraction)
        facts_path, summary_path = directory / 'checked.json', directory / 'summary.json'
        facts_path.write_text(json.dumps(checked), encoding='utf-8')
        facts = supported_facts(checked)
        summary_path.write_text(json.dumps({
            'status': 'needs_review', 'source': checked['source'],
            'source_facts_sha256': sha256(facts_path.read_bytes()).hexdigest(), 'facts': facts,
            'claims': [{'text': 'Machine parts ship from Detroit to Chicago.', 'fact_ids': ['fact-1', 'fact-2']}],
            'unresolved_issues': [],
        }), encoding='utf-8')
        return facts_path, summary_path
    return write
