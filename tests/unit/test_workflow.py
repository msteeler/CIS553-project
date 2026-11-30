import json

import pytest

from rfq.confirmation import FIELDS
from web import workflow


USER = {'id': 'user-1', 'username': 'analyst', 'display_name': 'Dana Analyst'}


@pytest.fixture
def rfq_dir(tmp_path):
    directory = tmp_path / 'rfq-1'
    directory.mkdir()
    return directory


def record(**changes):
    return {'id': 'rfq-1', 'title': 'rfq-1.pdf', 'description': '', 'documents': [], 'artifacts': {}, **changes}


# Artifact files

def test_save_json_refuses_to_overwrite(tmp_path):
    path = tmp_path / 'nested/a.json'
    workflow.save_json(path, {'a': 1})

    assert json.loads(path.read_text(encoding='utf-8')) == {'a': 1}
    with pytest.raises(FileExistsError):
        workflow.save_json(path, {'a': 2})


def test_save_json_rejects_nan(tmp_path):
    with pytest.raises(ValueError):
        workflow.save_json(tmp_path / 'a.json', {'a': float('nan')})


def test_artifact_paths_are_unique(tmp_path):
    first, second = workflow.artifact_path(tmp_path, 'checked'), workflow.artifact_path(tmp_path, 'checked')

    assert first != second
    assert first.name.startswith('checked-') and first.suffix == '.json'


# document_pages

def test_manual_description_becomes_first_page(rfq_dir):
    pages = workflow.document_pages(rfq_dir, record(description='Ship 10 pallets'))

    assert pages == [{'page': 1, 'text': 'Ship 10 pallets', 'method': 'manual', 'issue': None,
                      'document': 'Manual RFQ description', 'document_page': 1}]


def test_pdf_pages_are_numbered_across_documents(rfq_dir, monkeypatch):
    monkeypatch.setattr(workflow, 'read_pdf', lambda path: [
        {'page': 1, 'text': path.name + ' p1', 'method': 'native', 'issue': None},
        {'page': 2, 'text': path.name + ' p2', 'method': 'native', 'issue': None}])
    item = record(description='Notes', documents=[{'file': 'a.pdf', 'name': 'A.pdf'}, {'file': 'b.pdf', 'name': 'B.pdf'}])

    pages = workflow.document_pages(rfq_dir, item)

    assert [page['page'] for page in pages] == [1, 2, 3, 4, 5]
    assert [(page['document'], page['document_page']) for page in pages[1:]] == [
        ('A.pdf', 1), ('A.pdf', 2), ('B.pdf', 1), ('B.pdf', 2)]


def test_empty_rfq_is_refused(rfq_dir):
    with pytest.raises(ValueError, match='Upload a PDF or enter an RFQ description'):
        workflow.document_pages(rfq_dir, record(description='   '))


def test_oversized_package_is_refused(rfq_dir, monkeypatch):
    monkeypatch.setattr(workflow, 'make_chunks', lambda pages: [[]] * 21)

    with pytest.raises(ValueError, match='up to 20 extraction requests'):
        workflow.document_pages(rfq_dir, record(description='x'))


# review_inputs

def form(scope='shipment_1'):
    return {'scope': scope, 'requirements': {field: {'value': None, 'note': ''} for field in FIELDS}}


SOURCE = {'facts': [{'scope': 'shipment_1'}, {'scope': 'package'}]}


def test_valid_review_form_is_returned():
    assert workflow.review_inputs(form(), SOURCE) == form()


@pytest.mark.parametrize('value, message', [
    (None, 'Choose a shipment'),
    ({**form(), 'extra': 1}, 'Choose a shipment'),
    (form('shipment_9'), 'Choose a shipment'),
    ({'scope': 'shipment_1', 'requirements': {'origin': {'value': 'x', 'note': ''}}}, 'nine shipment fields'),
    ({'scope': 'shipment_1', 'requirements': {**form()['requirements'], 'origin': {'value': 'x'}}}, 'input note'),
    ({'scope': 'shipment_1', 'requirements': {**form()['requirements'],
                                              'origin': {'value': 'x', 'note': '', 'fact_ids': ['fact-1']}}}, 'input note'),
    ({'scope': 'shipment_1', 'requirements': {**form()['requirements'], 'origin': {'value': 'x', 'note': 3}}}, 'input note'),
])
def test_invalid_review_form_is_refused(value, message):
    with pytest.raises(ValueError, match=message):
        workflow.review_inputs(value, SOURCE)


# extract: background analysis end to end, with the model calls replaced

@pytest.fixture
def fake_models(monkeypatch, scenario_extraction):
    """Replace both LLM steps; everything else (checks, review draft, automation) runs for real."""
    calls = []

    def extract_facts(pages, response_path):
        calls.append('extract')
        return {key: scenario_extraction[key] for key in ['status', 'pages', 'chunks', 'facts', 'issues']}

    def summarize_facts(facts, response_path):
        from rfq.confirmation import supported_facts
        calls.append('summarize')
        return {'status': 'needs_review', 'model': 'test', 'response_id': 'r', 'facts': supported_facts(facts),
                'claims': [{'text': 'Ships Detroit to Chicago.', 'fact_ids': ['fact-1', 'fact-2']}],
                'review_context': {}, 'unresolved_issues': []}

    monkeypatch.setattr(workflow, 'extract_facts', extract_facts)
    monkeypatch.setattr(workflow, 'summarize_facts', summarize_facts)
    return calls


def test_extract_runs_full_pipeline_and_saves_artifacts(rfq_dir, fake_models):
    run = rfq_dir / 'run-1'
    stages = []

    artifacts = workflow.extract(run, record(description='Ship machine parts'), stages.append)

    assert stages == ['reading', 'extracting', 'summarizing']
    assert fake_models == ['extract', 'summarize']
    assert set(artifacts) == {'facts', 'checks', 'review_draft', 'checked', 'summary', 'confirmation_draft'}
    assert all((rfq_dir / path).is_file() for path in artifacts.values())
    assert artifacts['checked'] == 'run-1/checked.json'
    checked = json.loads((run / 'checked.json').read_text(encoding='utf-8'))
    assert checked['status'] == 'machine_checked'
    draft = json.loads((run / 'confirmation-draft.json').read_text(encoding='utf-8'))
    assert draft['rfq_id'] == 'rfq-1'
    assert draft['requirements']['origin']['value'] == 'Detroit, MI'
    assert (run / 'summary.txt').read_text(encoding='utf-8').startswith('RFQ summary')


def test_incomplete_extraction_saves_partial_results_and_fails(rfq_dir, fake_models, monkeypatch):
    monkeypatch.setattr(workflow, 'extract_facts', lambda pages, path: {
        'status': 'incomplete', 'pages': pages, 'chunks': [], 'facts': [], 'issues': []})
    run = rfq_dir / 'run-1'

    with pytest.raises(ValueError, match='Extraction incomplete'):
        workflow.extract(run, record(description='x'), lambda stage: None)
    assert (run / 'facts.json').is_file()
    assert not (run / 'checked.json').exists()


def test_extract_skips_summary_when_no_fact_passes_checks(rfq_dir, fake_models, scenario_extraction):
    for fact in scenario_extraction['facts']:
        fact['evidence'][0]['quote'] = 'not in the source'

    artifacts = workflow.extract(rfq_dir / 'run-1', record(description='x'), lambda stage: None)

    assert 'summary' not in artifacts
    assert fake_models == ['extract']


def test_summary_lists_excluded_proposals(rfq_dir, fake_models, scenario_extraction):
    scenario_extraction['facts'][0]['evidence'][0]['quote'] = 'Origin: Toledo, OH'
    scenario_extraction['pages'].append({'page': 2, 'text': '', 'method': 'ocr', 'issue': 'OCR found no text'})

    workflow.extract(rfq_dir / 'run-1', record(description='x'), lambda stage: None)

    summary = json.loads((rfq_dir / 'run-1/summary.json').read_text(encoding='utf-8'))
    assert 'origin: source proposal excluded pending review.' in summary['unresolved_issues']
    assert 'Page 2: inspect unreadable source text.' in summary['unresolved_issues']


def test_summary_without_chosen_scope_skips_confirmation_draft(rfq_dir, fake_models, scenario_extraction):
    scenario_extraction['facts'].append({**scenario_extraction['facts'][1], 'scope': 'shipment_2'})

    artifacts = workflow.extract(rfq_dir / 'run-1', record(description='x'), lambda stage: None)

    assert 'summary' in artifacts
    assert 'confirmation_draft' not in artifacts


# repair_exceptions

@pytest.fixture
def extracted(rfq_dir, fake_models, scenario_extraction):
    scenario_extraction['facts'][0]['evidence'][0]['quote'] = 'Origin: Toledo, OH'
    artifacts = workflow.extract(rfq_dir / 'run-1', record(description='x'), lambda stage: None)
    return record(description='x', artifacts=artifacts)


@pytest.mark.parametrize('edits', [None, {}, {'facts': 'fact-1'}, {'facts': [{'fact_id': 1}]}, {'facts': ['fact-1']}])
def test_repair_rejects_malformed_input(rfq_dir, extracted, edits):
    with pytest.raises(ValueError, match='detected-issue repairs'):
        workflow.repair_exceptions(rfq_dir, extracted, edits, 'Dana')


def test_repair_saves_new_checked_file_with_actor(rfq_dir, extracted):
    edits = {'facts': [{'fact_id': 'fact-1', 'decision': 'reject', 'note': 'Not in source.'}]}

    result = workflow.repair_exceptions(rfq_dir, extracted, edits, 'Dana')

    checked = json.loads((rfq_dir / result['checked']).read_text(encoding='utf-8'))
    assert checked['automation']['exceptions'] == []
    assert checked['automation']['repair_submitted_by'] == 'Dana'
    assert result['checked'] != 'run-1/checked.json'


# confirm_analysis

@pytest.fixture
def summarized(rfq_dir, fake_models):
    artifacts = workflow.extract(rfq_dir / 'run-1', record(description='x'), lambda stage: None)
    return record(description='x', artifacts=artifacts)


def test_saving_draft_does_not_confirm(rfq_dir, summarized):
    result = workflow.confirm_analysis(rfq_dir, summarized, {}, False, USER)

    assert set(result) == {'confirmation_draft'}
    draft = json.loads((rfq_dir / result['confirmation_draft']).read_text(encoding='utf-8'))
    assert draft['reviewer'] == 'Dana Analyst'
    assert draft['requirements_complete'] is False


def test_final_confirmation_records_actor_and_summary(rfq_dir, summarized):
    result = workflow.confirm_analysis(rfq_dir, summarized, {}, True, USER)

    confirmed = json.loads((rfq_dir / result['confirmed']).read_text(encoding='utf-8'))
    assert confirmed['status'] == 'confirmed'
    assert confirmed['shipment_summary'] == ('Machine parts. From Detroit, MI to Chicago, IL. '
                                             'Total weight: 1200 lb. Service: FTL.')
    assert confirmed['confirmation']['actor_user_id'] == 'user-1'
    assert confirmed['confirmation']['mode'] == 'overall_confirmation'
    assert confirmed['input_basis'] == 'source_with_user_details'


def test_final_confirmation_records_user_override(rfq_dir, summarized):
    edits = {'requirements': {'destination': {'value': 'Milwaukee, WI', 'note': 'Changed by shipper.'}}}

    result = workflow.confirm_analysis(rfq_dir, summarized, edits, True, USER)

    confirmed = json.loads((rfq_dir / result['confirmed']).read_text(encoding='utf-8'))
    assert confirmed['requirements']['destination'] == 'Milwaukee, WI'
    assert confirmed['input_basis'] == 'custom_scenario'
    assert confirmed['confirmation']['provenance']['destination']['basis'] == 'user_supplied'


def test_final_confirmation_blocks_missing_fields(rfq_dir, fake_models, scenario_extraction):
    del scenario_extraction['facts'][4]  # weight
    artifacts = workflow.extract(rfq_dir / 'run-1', record(description='x'), lambda stage: None)

    with pytest.raises(ValueError, match='Complete or clarify: weight'):
        workflow.confirm_analysis(rfq_dir, record(artifacts=artifacts), {}, True, USER)


def test_final_confirmation_blocks_delivery_before_pickup(rfq_dir, summarized):
    edits = {'requirements': {'delivery_window': {'value': {'start': '2026-11-20', 'end': '2026-11-21'}, 'note': 'x'}}}

    with pytest.raises(ValueError, match='pickup window, delivery window'):
        workflow.confirm_analysis(rfq_dir, summarized, edits, True, USER)
