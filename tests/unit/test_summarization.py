import json
from types import SimpleNamespace

import pytest

from rfq import summarization
from rfq.summarization import summarize_facts, summary_payload, summary_text


TEXT = 'Origin: Detroit, MI\nDestination: Chicago, IL'


def fact(field, value, quote, status='found'):
    return {'chunk_id': 'chunk-1', 'scope': 'shipment_1', 'field': field, 'status': status, 'value': value,
            'conditions': [], 'evidence': [{'segment_id': 'page-1', 'quote': quote}] if quote else []}


@pytest.fixture
def extraction():
    return {
        'status': 'reviewed',
        'pages': [{'page': 1, 'text': TEXT}],
        'chunks': [{'id': 'chunk-1', 'status': 'completed',
                    'segments': [{'id': 'page-1', 'page': 1, 'start': 0, 'end': len(TEXT), 'text': TEXT}]}],
        'facts': [fact('origin', 'Detroit, MI', 'Origin: Detroit, MI'),
                  fact('destination', 'Chicago, IL', 'Destination: Chicago, IL'),
                  fact('weight', None, None, status='missing')],
        'issues': [],
        'review': {'reviewer': 'Dana', 'issue_notes': 'None.'},
    }


class FakeClient:
    def __init__(self, response, calls):
        self.response, self.calls = response, calls
        self.responses = SimpleNamespace(create=self.create)

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return self.response

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def fake_response(claims=None, status='completed', output_text=None):
    text = output_text if output_text is not None else json.dumps({'claims': claims or []})
    return SimpleNamespace(status=status, output_text=text, model='test-model', id='resp-1',
                           model_dump_json=lambda indent=None: '{}')


@pytest.fixture
def live(monkeypatch):
    """Configure credentials and replace the OpenAI client with a recorded fake."""
    monkeypatch.setattr(summarization, 'load_dotenv', lambda *a, **k: None)
    monkeypatch.setenv('OPENAI_API_KEY', 'test-key')
    monkeypatch.setenv('OPENAI_MODEL', 'test-model')
    state = {'response': fake_response([{'text': 'Ships Detroit to Chicago.', 'fact_ids': ['fact-1', 'fact-2']}]),
             'calls': []}
    monkeypatch.setattr(summarization, 'OpenAI', lambda **kwargs: FakeClient(state['response'], state['calls']))
    return state


def test_payload_replaces_evidence_with_source_locations():
    payload = json.loads(summary_payload([{**fact('origin', 'Detroit, MI', 'Origin'), 'id': 'fact-1'}], ['issue'], {}))

    item = payload['facts'][0]
    assert 'evidence' not in item and 'chunk_id' not in item
    assert item['source_locations'] == [{'chunk_id': 'chunk-1', 'segment_id': 'page-1'}]
    assert payload['issues'] == ['issue']


@pytest.mark.parametrize('status', ['prepared', 'incomplete'])
def test_rejects_unfinished_extraction(extraction, tmp_path, status):
    extraction['status'] = status

    with pytest.raises(ValueError, match='completed extraction'):
        summarize_facts(extraction, tmp_path / 'summary.json')


def test_rejects_incomplete_chunk(extraction, tmp_path):
    extraction['chunks'][0]['status'] = 'failed'

    with pytest.raises(ValueError, match='chunk must be completed'):
        summarize_facts(extraction, tmp_path / 'summary.json')


def test_rejects_when_no_supported_facts(extraction, tmp_path):
    extraction['facts'] = [extraction['facts'][2]]

    with pytest.raises(ValueError, match='No found facts'):
        summarize_facts(extraction, tmp_path / 'summary.json')


def test_rejects_oversized_payload_without_truncating(extraction, tmp_path, monkeypatch):
    monkeypatch.setattr(summarization, 'MAX_SUMMARY_INPUT_CHARS', 10)

    with pytest.raises(ValueError, match='64,000'):
        summarize_facts(extraction, tmp_path / 'summary.json')


def test_rejects_existing_response_file(extraction, tmp_path):
    path = tmp_path / 'summary.json'
    path.write_text('{}', encoding='utf-8')

    with pytest.raises(FileExistsError):
        summarize_facts(extraction, path)


def test_requires_api_configuration(extraction, tmp_path, monkeypatch):
    monkeypatch.setattr(summarization, 'load_dotenv', lambda *a, **k: None)
    monkeypatch.delenv('OPENAI_API_KEY', raising=False)
    monkeypatch.setenv('OPENAI_MODEL', 'test-model')

    with pytest.raises(ValueError, match='OPENAI_API_KEY'):
        summarize_facts(extraction, tmp_path / 'summary.json')


def test_summary_links_claims_to_supported_facts(extraction, tmp_path, live):
    path = tmp_path / 'out/summary.json'

    summary = summarize_facts(extraction, path)

    assert summary['status'] == 'needs_review'
    assert [item['id'] for item in summary['facts']] == ['fact-1', 'fact-2']
    assert summary['claims'][0]['fact_ids'] == ['fact-1', 'fact-2']
    assert summary['review_context'] == {'reviewer': 'Dana', 'notes': 'None.'}
    assert any('weight' in issue and 'missing' in issue for issue in summary['unresolved_issues'])
    assert path.is_file()
    sent = json.loads(live['calls'][0]['input'])
    assert [item['field'] for item in sent['facts']] == ['origin', 'destination']
    assert live['calls'][0]['store'] is False


def test_fact_with_bad_evidence_is_excluded_not_summarized(extraction, tmp_path, live):
    extraction['facts'][1]['evidence'][0]['quote'] = 'Destination: Toledo'
    live['response'] = fake_response([{'text': 'Origin is Detroit.', 'fact_ids': ['fact-1']}])

    summary = summarize_facts(extraction, tmp_path / 'summary.json')

    assert [item['id'] for item in summary['facts']] == ['fact-1']
    assert any('not an exact source excerpt' in issue for issue in summary['unresolved_issues'])


@pytest.mark.parametrize('response, message', [
    (fake_response(status='incomplete'), 'incomplete or refused'),
    (fake_response(output_text='not json'), 'Invalid summary output'),
    (fake_response([]), 'no claims'),
    (fake_response([{'text': 'Unlinked claim.', 'fact_ids': ['fact-3']}]), 'invalid fact links'),
    (fake_response([{'text': '  ', 'fact_ids': ['fact-1']}]), 'empty claim'),
    (fake_response([{'text': 'No links.', 'fact_ids': []}]), 'invalid fact links'),
])
def test_rejects_invalid_model_output(extraction, tmp_path, live, response, message):
    live['response'] = response

    with pytest.raises(ValueError, match=message):
        summarize_facts(extraction, tmp_path / 'summary.json')


def test_summary_text_lists_claims_and_issues():
    text = summary_text({'claims': [{'text': 'Ships Monday.', 'fact_ids': ['fact-1', 'fact-2']}],
                         'unresolved_issues': ['Weight missing.']})

    assert text == ('RFQ summary\nStatus: needs_review\n\n- Ships Monday. [fact-1, fact-2]\n'
                    '\nUnresolved issues:\n- Weight missing.\n')


def test_summary_text_omits_empty_issue_section():
    text = summary_text({'claims': [{'text': 'Ships Monday.', 'fact_ids': ['fact-1']}], 'unresolved_issues': []})

    assert 'Unresolved issues' not in text
