import json
from types import SimpleNamespace

import pytest

from rfq import extraction as extraction_module
from rfq.extraction import extract_chunk, extract_facts


SCHEMA = json.loads((extraction_module.ROOT / 'schemas/extraction.json').read_text(encoding='utf-8'))
PAGES = [{'page': 1, 'text': 'Origin: Detroit, MI', 'method': 'native', 'issue': None},
         {'page': 2, 'text': '', 'method': 'ocr', 'issue': 'OCR found no text; inspect the original page.'}]


def fact(field='origin', value='Detroit, MI'):
    return {'scope': 'shipment_1', 'field': field, 'status': 'found', 'value': value, 'conditions': [],
            'evidence': [{'segment_id': 'page-1', 'quote': 'Origin: Detroit, MI'}]}


def fake_response(value=None, status='completed', output_text=None, response_id='resp-1'):
    text = output_text if output_text is not None else json.dumps(value)
    return SimpleNamespace(status=status, output_text=text, id=response_id, model='test-model',
                           model_dump_json=lambda indent=None: '{}')


class FakeClient:
    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.responses = SimpleNamespace(create=self.create)

    def create(self, **kwargs):
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


@pytest.fixture
def live(monkeypatch):
    monkeypatch.setattr(extraction_module, 'load_dotenv', lambda *a, **k: None)
    monkeypatch.setenv('OPENAI_API_KEY', 'test-key')
    monkeypatch.setenv('OPENAI_MODEL', 'test-model')

    def install(*outcomes):
        monkeypatch.setattr(extraction_module, 'OpenAI', lambda **kwargs: FakeClient(outcomes))
    return install


def test_dry_run_prepares_chunks_without_api_call(tmp_path, monkeypatch):
    monkeypatch.setattr(extraction_module, 'OpenAI', None)

    result = extract_facts(PAGES, tmp_path / 'facts.response.json', dry_run=True)

    assert result['status'] == 'prepared'
    assert [chunk['status'] for chunk in result['chunks']] == ['not_attempted']
    assert result['chunks'][0]['response_file'] == 'facts.response.json'
    assert result['issues'] == ['Page 2: OCR found no text; inspect the original page.']
    assert not (tmp_path / 'facts.response.json').exists()


def test_multiple_chunks_get_numbered_response_files(tmp_path, monkeypatch):
    monkeypatch.setattr(extraction_module, 'make_chunks', lambda pages: [[{'id': 'a'}], [{'id': 'b'}]])

    result = extract_facts(PAGES, tmp_path / 'facts.json', dry_run=True)

    assert [chunk['response_file'] for chunk in result['chunks']] == ['facts.chunk-1.json', 'facts.chunk-2.json']
    assert any('split into sections' in issue for issue in result['issues'])


def test_rejects_pages_without_text(tmp_path):
    with pytest.raises(ValueError, match='No readable text'):
        extract_facts([{'page': 1, 'text': '', 'method': 'none', 'issue': None}], tmp_path / 'r.json', dry_run=True)


def test_rejects_existing_response_file_before_any_request(tmp_path):
    path = tmp_path / 'facts.json'
    path.write_text('{}', encoding='utf-8')

    with pytest.raises(FileExistsError):
        extract_facts(PAGES, path, dry_run=True)


def test_requires_api_configuration(tmp_path, monkeypatch):
    monkeypatch.setattr(extraction_module, 'load_dotenv', lambda *a, **k: None)
    monkeypatch.setenv('OPENAI_API_KEY', 'test-key')
    monkeypatch.delenv('OPENAI_MODEL', raising=False)

    with pytest.raises(ValueError, match='OPENAI_MODEL'):
        extract_facts(PAGES, tmp_path / 'facts.json')


def test_successful_extraction_tags_facts_with_chunk(tmp_path, live):
    live(fake_response({'facts': [fact()], 'issues': ['Weight not stated.']}))

    result = extract_facts(PAGES, tmp_path / 'out/facts.json')

    assert result['status'] == 'needs_review'
    assert result['model'] == 'test-model'
    assert result['chunks'][0]['status'] == 'completed'
    assert result['chunks'][0]['response_id'] == 'resp-1'
    assert result['facts'] == [{'chunk_id': 'chunk-1', **fact()}]
    assert 'chunk-1: Weight not stated.' in result['issues']
    assert (tmp_path / 'out/facts.json').is_file()


def test_failed_chunk_marks_extraction_incomplete(tmp_path, live, monkeypatch):
    monkeypatch.setattr(extraction_module, 'make_chunks', lambda pages: [[{'id': 'a'}], [{'id': 'b'}], [{'id': 'c'}]])
    live(fake_response({'facts': [fact()], 'issues': []}), fake_response(status='incomplete'))

    result = extract_facts(PAGES, tmp_path / 'facts.json')

    assert result['status'] == 'incomplete'
    assert [chunk['status'] for chunk in result['chunks']] == ['completed', 'failed', 'not_attempted']
    assert result['chunks'][1]['failure']['code'] == 'model_output'
    assert result['chunks'][1]['failure']['retryable'] is True
    assert len(result['facts']) == 1


def test_extract_chunk_writes_raw_response_once(tmp_path):
    path = tmp_path / 'r.json'
    client = FakeClient([fake_response({'facts': [], 'issues': []})])

    value, _ = extract_chunk(client, [], 'test-model', 'prompt', SCHEMA, path)

    assert value == {'facts': [], 'issues': []}
    assert path.read_text(encoding='utf-8') == '{}\n'
    with pytest.raises(FileExistsError):
        extract_chunk(FakeClient([fake_response({'facts': [], 'issues': []})]), [], 'm', 'p', SCHEMA, path)


@pytest.mark.parametrize('response, message', [
    (fake_response(output_text='{not json'), 'Invalid extraction output'),
    (fake_response({'facts': [{'scope': 'x'}], 'issues': []}), 'Invalid extraction output'),
    (fake_response(status='incomplete', output_text=''), 'incomplete or refused'),
])
def test_extract_chunk_rejects_bad_model_output(tmp_path, response, message):
    with pytest.raises(ValueError, match=message):
        extract_chunk(FakeClient([response]), [], 'test-model', 'prompt', SCHEMA, tmp_path / 'r.json')
