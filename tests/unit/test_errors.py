import httpx
import pytest
from openai import APIConnectionError, APITimeoutError

from rfq.errors import extraction_failure, failure_details


class StatusError(Exception):
    def __init__(self, status_code, message='provider error'):
        super().__init__(message)
        self.status_code = status_code


REQUEST = httpx.Request('POST', 'https://example.invalid/v1/responses')


@pytest.mark.parametrize('status, code, retryable', [
    (401, 'api_auth', False),
    (403, 'api_permission', False),
    (404, 'api_model', False),
    (429, 'api_quota', True),
    (500, 'api_service', True),
    (503, 'api_service', True),
    (400, 'api_request', False),
    (422, 'api_request', False),
    (408, 'api_timeout', True),
])
def test_http_status_maps_to_failure_code(status, code, retryable):
    details = failure_details(StatusError(status))

    assert details['code'] == code
    assert details['retryable'] is retryable
    assert details['http_status'] == status


def test_status_is_found_on_wrapped_cause():
    try:
        try:
            raise StatusError(429)
        except StatusError as error:
            raise ValueError('wrapper') from error
    except ValueError as wrapped:
        details = failure_details(wrapped)

    assert details['code'] == 'api_quota'
    assert details['http_status'] == 429


def test_status_parsed_from_saved_string():
    details = failure_details('Error code: 401 - invalid key')

    assert details['code'] == 'api_auth'
    assert details['http_status'] == 401


def test_upstream_tls_failure_named_in_message():
    details = failure_details(StatusError(502, 'TLS handshake failed'))

    assert 'upstream connection' in details['message']


def test_timeout_exception_is_retryable():
    details = failure_details(APITimeoutError(request=REQUEST))

    assert details['code'] == 'api_timeout'
    assert details['retryable'] is True
    assert details['error_type'] == 'APITimeoutError'


def test_connection_exception_is_retryable():
    details = failure_details(APIConnectionError(request=REQUEST))

    assert details['code'] == 'api_connection'
    assert details['retryable'] is True


@pytest.mark.parametrize('message, code', [
    ('Set OPENAI_API_KEY and OPENAI_MODEL in .env', 'api_configuration'),
    ('Summary input exceeds 64,000 characters.', 'summary_limit'),
    ('No readable text to extract from', 'document_reading'),
    ('Invalid extraction output; inspect x.json', 'model_output'),
])
def test_message_text_maps_to_failure_code(message, code):
    assert failure_details(ValueError(message))['code'] == code


def test_os_error_maps_to_file_access():
    assert failure_details(PermissionError('denied'))['code'] == 'file_access'


def test_unknown_error_is_generic_and_not_retryable():
    details = failure_details(RuntimeError('unexpected'))

    assert details['code'] == 'processing_error'
    assert details['retryable'] is False
    assert details['http_status'] is None
    assert details['error_type'] == 'RuntimeError'


def test_extraction_failure_none_when_no_chunk_failed():
    assert extraction_failure({'chunks': [{'status': 'completed'}]}) is None
    assert extraction_failure({}) is None


def test_extraction_failure_reports_section_progress():
    extraction = {'chunks': [
        {'status': 'completed'},
        {'status': 'failed', 'error': 'Error code: 429'},
        {'status': 'not_attempted'},
    ]}

    failure = extraction_failure(extraction)

    assert failure['code'] == 'api_quota'
    assert (failure['section'], failure['total_sections'], failure['completed_sections']) == (2, 3, 1)
    assert failure['message'].endswith('Section 2 of 3; 1 completed.')


def test_extraction_failure_prefers_saved_failure_record():
    saved = {'code': 'api_auth', 'message': 'Saved message.', 'retryable': False}
    extraction = {'chunks': [{'status': 'failed', 'failure': saved}]}

    failure = extraction_failure(extraction)

    assert failure['code'] == 'api_auth'
    assert failure['message'] == 'Saved message. Section 1 of 1; 0 completed.'
    assert saved['message'] == 'Saved message.'
