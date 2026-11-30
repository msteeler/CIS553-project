from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from web import auth


@pytest.fixture(autouse=True)
def clear_attempts():
    auth.ATTEMPTS.clear()
    yield
    auth.ATTEMPTS.clear()


def request_from(host):
    return SimpleNamespace(client=SimpleNamespace(host=host) if host else None)


def test_credentials_normalize_username_case():
    assert auth.credentials({'username': 'Analyst.One', 'password': 'p' * 12}) == ('analyst.one', 'p' * 12)


@pytest.mark.parametrize('username', ['ab', 'a' * 81, 'has space', 'semi;colon', None, 42])
def test_credentials_reject_invalid_username(username):
    with pytest.raises(ValueError, match='Username'):
        auth.credentials({'username': username, 'password': 'p' * 12})


@pytest.mark.parametrize('password', ['p' * 11, 'p' * 129, None])
def test_credentials_reject_invalid_password_length(password):
    with pytest.raises(ValueError, match='password'):
        auth.credentials({'username': 'analyst', 'password': password})


def test_credentials_accept_length_bounds():
    auth.credentials({'username': 'abc', 'password': 'p' * 12})
    auth.credentials({'username': 'a' * 80, 'password': 'p' * 128})


def test_password_hash_is_salted_and_verifiable():
    first, second = auth.password_hash('correct horse battery'), auth.password_hash('correct horse battery')

    assert first != second
    assert auth.valid_password('correct horse battery', first)
    assert not auth.valid_password('wrong horse battery', first)


def test_password_hash_is_deterministic_for_fixed_salt():
    salt = '00' * 16

    assert auth.password_hash('secret password', salt) == auth.password_hash('secret password', salt)
    assert auth.password_hash('secret password', salt).startswith(salt + ':')


def test_throttle_blocks_eleventh_attempt_within_a_minute():
    for _ in range(10):
        auth.throttle(request_from('10.0.0.1'))

    with pytest.raises(HTTPException) as caught:
        auth.throttle(request_from('10.0.0.1'))
    assert caught.value.status_code == 429


def test_throttle_counts_clients_separately():
    for _ in range(10):
        auth.throttle(request_from('10.0.0.1'))

    auth.throttle(request_from('10.0.0.2'))
    auth.throttle(request_from(None))


def test_throttle_expires_old_attempts(monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(auth.time, 'monotonic', lambda: clock[0])
    for _ in range(10):
        auth.throttle(request_from('10.0.0.1'))

    clock[0] += 61
    auth.throttle(request_from('10.0.0.1'))

    assert len(auth.ATTEMPTS['10.0.0.1']) == 1
