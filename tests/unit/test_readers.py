from types import SimpleNamespace

import pytest

from rfq import readers
from rfq.readers import ocr_page, read_pdf


class FakeDocument:
    def __init__(self, texts):
        self.pages = [SimpleNamespace(extract_text=lambda text=text: text) for text in texts]

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


@pytest.fixture
def pdf(tmp_path):
    path = tmp_path / 'rfq.pdf'
    path.write_bytes(b'%PDF-1.4')
    return path


def use_document(monkeypatch, texts):
    monkeypatch.setattr(readers.pdfplumber, 'open', lambda source: FakeDocument(texts))


def test_rejects_missing_file(tmp_path):
    with pytest.raises(ValueError, match='existing PDF'):
        read_pdf(tmp_path / 'missing.pdf')


def test_rejects_non_pdf(tmp_path):
    path = tmp_path / 'rfq.docx'
    path.write_bytes(b'x')

    with pytest.raises(ValueError, match='PDF files only'):
        read_pdf(path)


def test_rejects_empty_document(pdf, monkeypatch):
    use_document(monkeypatch, [])

    with pytest.raises(ValueError, match='no pages'):
        read_pdf(pdf)


def test_native_text_is_stripped_and_numbered(pdf, monkeypatch):
    use_document(monkeypatch, ['  Origin: Detroit \n', 'Destination: Chicago'])

    pages = read_pdf(pdf)

    assert pages == [
        {'page': 1, 'text': 'Origin: Detroit', 'method': 'native', 'issue': None},
        {'page': 2, 'text': 'Destination: Chicago', 'method': 'native', 'issue': None},
    ]


def test_blank_page_uses_ocr(pdf, monkeypatch):
    use_document(monkeypatch, [None])
    monkeypatch.setattr(readers, 'ocr_page', lambda page: 'Scanned text')

    assert read_pdf(pdf) == [{'page': 1, 'text': 'Scanned text', 'method': 'ocr', 'issue': None}]


def test_empty_ocr_result_is_flagged(pdf, monkeypatch):
    use_document(monkeypatch, [''])
    monkeypatch.setattr(readers, 'ocr_page', lambda page: '')

    [page] = read_pdf(pdf)

    assert page['method'] == 'ocr'
    assert page['issue'].startswith('OCR found no text')


def test_ocr_failure_is_recorded_not_raised(pdf, monkeypatch):
    def fail(page):
        raise RuntimeError('Tesseract is not installed or is not on PATH.')
    use_document(monkeypatch, ['Native', ''])
    monkeypatch.setattr(readers, 'ocr_page', fail)

    pages = read_pdf(pdf)

    assert pages[0]['method'] == 'native'
    assert pages[1]['issue'] == 'OCR failed: Tesseract is not installed or is not on PATH.'


def test_ocr_can_be_disabled(pdf, monkeypatch):
    use_document(monkeypatch, [''])
    monkeypatch.setattr(readers, 'ocr_page', lambda page: pytest.fail('OCR should not run'))

    assert read_pdf(pdf, use_ocr=False) == [{'page': 1, 'text': '', 'method': 'none', 'issue': None}]


def test_ocr_page_requires_tesseract(monkeypatch):
    monkeypatch.setattr(readers.shutil, 'which', lambda name: None)

    with pytest.raises(RuntimeError, match='Tesseract is not installed'):
        ocr_page(object())


def test_ocr_page_reports_engine_error(monkeypatch):
    image = SimpleNamespace(original=SimpleNamespace(save=lambda path: None))
    page = SimpleNamespace(to_image=lambda resolution: image)
    monkeypatch.setattr(readers.shutil, 'which', lambda name: '/usr/bin/tesseract')
    monkeypatch.setattr(readers.subprocess, 'run',
                        lambda *a, **k: SimpleNamespace(returncode=1, stderr='bad image', stdout=''))

    with pytest.raises(RuntimeError, match='bad image'):
        ocr_page(page)


def test_ocr_page_returns_stripped_output(monkeypatch):
    image = SimpleNamespace(original=SimpleNamespace(save=lambda path: None))
    page = SimpleNamespace(to_image=lambda resolution: image)
    monkeypatch.setattr(readers.shutil, 'which', lambda name: '/usr/bin/tesseract')
    monkeypatch.setattr(readers.subprocess, 'run',
                        lambda *a, **k: SimpleNamespace(returncode=0, stderr='', stdout='  Scanned  \n'))

    assert ocr_page(page) == 'Scanned'
