"""Fixtures for API tests: an isolated app, per-user HTTP clients and seeded records.

Each test gets its own SQLite database and data directory. Users sign in through
the real authentication endpoints so session cookies and CSRF tokens behave as
they do in the browser. Publications are seeded directly because publishing
through the API requires the LLM extraction pipeline.
"""

import hashlib
import os
import secrets
import tempfile
from dataclasses import dataclass
from uuid import uuid4

import pytest

# web.app builds a module-level app on import; keep it out of the repository.
os.environ.setdefault('RFQ_APP_DATA', tempfile.mkdtemp(prefix='rfq-api-tests-'))

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import select  # noqa: E402

from web import admin, auth, store  # noqa: E402
from web.app import create_app  # noqa: E402


PASSWORD = 'correct horse battery staple'


def fast_password_hash(password, salt=None):
    """Same salt:digest format as production, with far fewer PBKDF2 rounds.

    Hash strength is not under test here; 600,000 rounds per sign-in would
    make the suite slow without exercising any additional access rule.
    """
    salt = salt or secrets.token_hex(16)
    return salt + ':' + hashlib.pbkdf2_hmac('sha256', password.encode(), bytes.fromhex(salt), 1000).hex()


@dataclass
class User:
    client: TestClient
    id: str
    username: str
    role: str
    csrf: str


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setattr(auth, 'password_hash', fast_password_hash)
    auth.ATTEMPTS.clear()  # the sign-in throttle is module state shared across tests
    application = create_app(tmp_path / 'data', 'sqlite:///' + str(tmp_path / 'test.sqlite3'))
    store.initialize_database(application.state.db)
    yield application
    application.state.db.dispose()
    auth.ATTEMPTS.clear()


@pytest.fixture
def db(app):
    return app.state.db


def user_id(db, username):
    with db.connect() as connection:
        return connection.execute(select(store.users.c.id).where(store.users.c.username == username)).scalar_one()


def sign_in(app, username, action='login', role=None):
    client = TestClient(app)
    body = {'username': username, 'password': PASSWORD}
    if role is not None:
        body['role'] = role
    response = client.post('/api/auth/' + action, json=body)
    assert response.status_code == 200, response.text
    data = response.json()
    client.headers['x-csrf-token'] = data['csrf']
    return User(client, user_id(app.state.db, username), username, data['role'], data['csrf'])


@pytest.fixture
def make_user(app):
    def make(username, role):
        if role == 'admin':
            admin.create_admin(app.state.db, username, PASSWORD)
            return sign_in(app, username)
        return sign_in(app, username, action='register', role=role)
    return make


@pytest.fixture
def requirements():
    return {
        'origin': 'Detroit, MI',
        'destination': 'Chicago, IL',
        'cargo': 'Machine parts',
        'transportation': 'FTL',
        'weight': {'amount': '1200', 'unit': 'lb'},
        'dimensions': {'values': ['48', '40', '36'], 'unit': 'in', 'axis_order': 'length_width_height'},
        'pickup_window': {'start': '2026-12-01', 'end': '2026-12-02'},
        'delivery_window': {'start': '2026-12-03', 'end': '2026-12-05'},
        'special_requirements': [],
    }


@pytest.fixture
def seed_rfq(app, db):
    """Insert a confirmed RFQ owned by `owner`, optionally with an open publication."""
    def seed(owner, requirements, *, title='Detroit to Chicago', publish=True):
        record = {'id': str(uuid4()), 'owner': owner.id, 'title': title, 'description': '',
                  'business_status': 'Confirmed',
                  'processing': {'status': 'idle', 'stage': 'confirmed', 'error': None},
                  'documents': [], 'artifacts': {}, 'estimates': [], 'history': [],
                  'updated_at': store.timestamp()}
        store.insert_record(db, record)
        (app.state.data_dir / record['id']).mkdir()
        publication = None
        if publish:
            publication = {'id': str(uuid4()), 'rfq_id': record['id'], 'title': title,
                           'requirements_revision': 'revision-1', 'requirements': requirements,
                           'summary': 'Machine parts, Detroit to Chicago.',
                           'input_basis': 'source_with_user_details',
                           'confirmed_file': 'confirmed.json', 'confirmed_sha256': '0' * 64,
                           'documents': [], 'fingerprint': '1' * 64,
                           'published_at': store.timestamp(), 'published_by': owner.username}
            with db.begin() as connection:
                connection.execute(store.publications.insert().values(
                    id=publication['id'], rfq_id=record['id'], owner=owner.id, status='open', data=publication))
        return record['id'], publication['id'] if publication else None
    return seed

