"""Startup admin configuration never grants privileges to an existing user."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from web import admin, auth, store


PASSWORD = 'startup admin test password'


@pytest.fixture(autouse=True)
def admin_environment(monkeypatch):
    monkeypatch.setenv('RFQ_ADMIN_USERNAME', 'startup_admin')
    monkeypatch.setenv('RFQ_ADMIN_PASSWORD', PASSWORD)


def test_startup_admin_can_sign_in(app):
    with TestClient(app) as client:
        response = client.post('/api/auth/login', json={'username': 'startup_admin', 'password': PASSWORD})
        assert response.status_code == 200
        assert response.json()['role'] == 'admin'
    with app.state.db.connect() as connection:
        event = connection.scalar(select(store.admin_events.c.details))
        assert event['via'] == 'environment'
        assert PASSWORD not in str(event)


def test_repeated_setup_preserves_existing_password(db, monkeypatch):
    admin.bootstrap_admin(db)
    monkeypatch.setenv('RFQ_ADMIN_PASSWORD', 'a different valid password')
    admin.bootstrap_admin(db)
    with db.connect() as connection:
        users = connection.execute(select(store.users)).mappings().all()
    assert len(users) == 1
    assert auth.valid_password(PASSWORD, users[0]['password_hash'])


def test_setup_does_not_promote_existing_user(db, make_user, monkeypatch):
    make_user('existing_vendor', 'vendor')
    monkeypatch.setenv('RFQ_ADMIN_USERNAME', 'EXISTING_VENDOR')
    with pytest.raises(ValueError, match='non-admin account'):
        admin.bootstrap_admin(db)
    with db.connect() as connection:
        assert connection.scalar(select(store.users.c.role)) == 'vendor'


@pytest.mark.parametrize('missing', ['RFQ_ADMIN_USERNAME', 'RFQ_ADMIN_PASSWORD'])
def test_incomplete_setup_is_rejected(db, monkeypatch, missing):
    monkeypatch.delenv(missing)
    with pytest.raises(ValueError, match='Set both'):
        admin.bootstrap_admin(db)


def test_setup_is_optional(db, monkeypatch):
    monkeypatch.delenv('RFQ_ADMIN_USERNAME')
    monkeypatch.delenv('RFQ_ADMIN_PASSWORD')
    admin.bootstrap_admin(db)
    with db.connect() as connection:
        assert connection.scalar(select(store.users.c.id)) is None


def test_invalid_password_is_rejected(db, monkeypatch):
    monkeypatch.setenv('RFQ_ADMIN_PASSWORD', 'short')
    with pytest.raises(ValueError, match='password'):
        admin.bootstrap_admin(db)
    with db.connect() as connection:
        assert connection.scalar(select(store.users.c.id)) is None
