import hashlib
import json

import pytest

from rfq.review import load_extraction, save_review, start_review


TEXT = 'Origin: Detroit, MI\nDestination: Chicago, IL\nWeight: 1,200 lb'


def fact(field, value, quote, status='found'):
    return {'chunk_id': 'chunk-1', 'scope': 'shipment_1', 'field': field, 'status': status,
            'value': value, 'conditions': [], 'evidence': [{'segment_id': 'page-1', 'quote': quote}] if quote else []}


@pytest.fixture
def extraction():
    return {
        'status': 'needs_review',
        'pages': [{'page': 1, 'text': TEXT, 'method': 'native', 'issue': None}],
        'chunks': [{'id': 'chunk-1', 'status': 'completed',
                    'segments': [{'id': 'page-1', 'page': 1, 'start': 0, 'end': len(TEXT), 'text': TEXT}]}],
        'facts': [fact('origin', 'Detroit, MI', 'Origin: Detroit, MI'),
                  fact('destination', 'Chicago, IL', 'Destination: Chicago, IL')],
        'issues': [],
    }


def write(path, data):
    path.write_text(json.dumps(data), encoding='utf-8')
    return path


@pytest.fixture
def paths(tmp_path, extraction):
    source = write(tmp_path / 'facts.json', extraction)
    return source, tmp_path / 'review.json'


def completed_draft(paths, decisions=('accept', 'accept'), **changes):
    source, review_path = paths
    draft = start_review(source, review_path)
    draft.update(reviewer='Dana Reviewer', issues_reviewed=True)
    for entry, decision in zip(draft['facts'], decisions):
        entry['decision'] = decision
    draft.update(changes)
    return draft


def save(paths, draft):
    write(paths[1], draft)
    return save_review(paths[1])


def test_load_extraction_returns_content_hash(paths):
    data, digest = load_extraction(paths[0])

    assert digest == hashlib.sha256(paths[0].read_bytes()).hexdigest()
    assert len(data['facts']) == 2


@pytest.mark.parametrize('status', ['prepared', 'incomplete', None])
def test_load_extraction_rejects_unfinished_status(tmp_path, extraction, status):
    extraction['status'] = status

    with pytest.raises(ValueError, match='completed extraction'):
        load_extraction(write(tmp_path / 'facts.json', extraction))


def test_load_extraction_rejects_incomplete_chunk(tmp_path, extraction):
    extraction['chunks'][0]['status'] = 'failed'

    with pytest.raises(ValueError, match='chunks must be completed'):
        load_extraction(write(tmp_path / 'facts.json', extraction))


def test_start_review_creates_pending_decision_per_fact(paths):
    draft = start_review(*paths)

    assert draft['status'] == 'draft'
    assert draft['source_facts_file'] == 'facts.json'
    assert [entry['fact_id'] for entry in draft['facts']] == ['fact-1', 'fact-2']
    assert {entry['decision'] for entry in draft['facts']} == {'pending'}
    assert all(entry['check_errors'] == [] for entry in draft['facts'])


def test_start_review_records_evidence_errors(tmp_path, extraction):
    extraction['facts'][0]['evidence'][0]['quote'] = 'Origin: Toledo, OH'
    source = write(tmp_path / 'facts.json', extraction)

    draft = start_review(source, tmp_path / 'review.json')

    assert 'not an exact source excerpt' in draft['facts'][0]['check_errors'][0]


def test_start_review_rejects_empty_extraction(tmp_path, extraction):
    extraction['facts'] = []

    with pytest.raises(ValueError, match='no extracted facts'):
        start_review(write(tmp_path / 'facts.json', extraction), tmp_path / 'review.json')


def test_save_review_accepts_all_and_records_reviewer(paths):
    result = save(paths, completed_draft(paths))

    assert result['status'] == 'reviewed'
    assert len(result['facts']) == 2
    assert result['review']['reviewer'] == 'Dana Reviewer'
    assert [item['decision'] for item in result['review']['decisions']] == ['accept', 'accept']


def test_save_review_drops_rejected_fact(paths):
    draft = completed_draft(paths, ('accept', 'reject'))
    draft['facts'][1]['note'] = 'Wrong destination.'

    result = save(paths, draft)

    assert [item['field'] for item in result['facts']] == ['origin']


def test_save_review_applies_valid_correction(paths):
    draft = completed_draft(paths, ('correct', 'accept'))
    draft['facts'][0].update(note='Add condition.', replacement={'conditions': ['Dock 4 only']})

    result = save(paths, draft)

    assert result['facts'][0]['conditions'] == ['Dock 4 only']


@pytest.mark.parametrize('changes, message', [
    ({'reviewer': '  '}, 'reviewer'),
    ({'issues_reviewed': False}, 'issues_reviewed'),
    ({'remaining_issues': ['']}, 'remaining_issues'),
])
def test_save_review_rejects_incomplete_header(paths, changes, message):
    with pytest.raises(ValueError, match=message):
        save(paths, completed_draft(paths, **changes))


def test_save_review_rejects_pending_decision(paths):
    with pytest.raises(ValueError, match='pending decisions remain'):
        save(paths, completed_draft(paths, ('accept', 'pending')))


def test_save_review_requires_note_for_rejection(paths):
    with pytest.raises(ValueError, match='explain the correction or rejection'):
        save(paths, completed_draft(paths, ('reject', 'accept')))


def test_save_review_rejects_edited_original(paths):
    draft = completed_draft(paths)
    draft['facts'][0]['original']['value'] = 'Toledo, OH'

    with pytest.raises(ValueError, match='leave original unchanged'):
        save(paths, draft)


def test_save_review_rejects_missing_decision(paths):
    draft = completed_draft(paths)
    draft['facts'].pop()

    with pytest.raises(ValueError, match='exactly one decision'):
        save(paths, draft)


def test_save_review_rejects_noop_correction(paths):
    draft = completed_draft(paths, ('correct', 'accept'))
    draft['facts'][0].update(note='Same.', replacement={'value': 'Detroit, MI'})

    with pytest.raises(ValueError, match='no correction was made'):
        save(paths, draft)


def test_save_review_rejects_correction_with_chunk_id(paths):
    draft = completed_draft(paths, ('correct', 'accept'))
    draft['facts'][0].update(note='Move.', replacement={'chunk_id': 'chunk-2'})

    with pytest.raises(ValueError, match='replacement must contain changed fact fields'):
        save(paths, draft)


def test_save_review_rejects_replacement_without_correct(paths):
    draft = completed_draft(paths)
    draft['facts'][0]['replacement'] = {'value': 'Toledo, OH'}

    with pytest.raises(ValueError, match='only allowed with decision correct'):
        save(paths, draft)


def test_save_review_rejects_correction_unsupported_by_source(paths):
    draft = completed_draft(paths, ('correct', 'accept'))
    draft['facts'][0].update(note='Typo.', replacement={'evidence': [{'segment_id': 'page-1', 'quote': 'Origin: Toledo'}]})

    with pytest.raises(ValueError, match='Evidence errors remain.*fact-1'):
        save(paths, draft)


def test_save_review_rejects_changed_source(paths, extraction):
    draft = completed_draft(paths)
    extraction['issues'] = ['changed after draft']
    write(paths[0], extraction)

    with pytest.raises(ValueError, match='Source facts changed'):
        save(paths, draft)


def test_save_review_requires_issue_notes_when_source_has_issues(tmp_path, extraction):
    extraction['issues'] = ['Page 2: OCR found no text.']
    paths = (write(tmp_path / 'facts.json', extraction), tmp_path / 'review.json')

    with pytest.raises(ValueError, match='issue_notes'):
        save(paths, completed_draft(paths))

    result = save(paths, completed_draft(paths, issue_notes='Page 2 is blank.', remaining_issues=[]))
    assert result['issues'] == []
    assert result['review']['original_issues'] == ['Page 2: OCR found no text.']
