"""API access isolation: authentication, sessions, roles, ownership and vendor privacy.

System_Architecture.md requires tests for access isolation. Each rule is checked
through the HTTP API, with a positive control where a denial could otherwise
pass vacuously (for example, a 404 caused by a wrong ID rather than by the
ownership filter).
"""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from web import store


FAKE = 'does-not-exist'
VERSION = {'version': 1}

# (method, path template, allowed role). {rfq} and {pub} are filled per test.
ENDPOINTS = [
    ('GET', '/api/rfqs', 'analyst'),
    ('POST', '/api/rfqs', 'analyst'),
    ('GET', '/api/rfqs/{rfq}', 'analyst'),
    ('POST', '/api/rfqs/{rfq}/documents', 'analyst'),
    ('GET', '/api/rfqs/{rfq}/documents/doc', 'analyst'),
    ('POST', '/api/rfqs/{rfq}/analyze', 'analyst'),
    ('POST', '/api/rfqs/{rfq}/review', 'analyst'),
    ('POST', '/api/rfqs/{rfq}/summarize', 'analyst'),
    ('POST', '/api/rfqs/{rfq}/confirmation', 'analyst'),
    ('POST', '/api/rfqs/{rfq}/publish', 'analyst'),
    ('POST', '/api/rfqs/{rfq}/close', 'analyst'),
    ('POST', '/api/rfqs/{rfq}/compare', 'analyst'),
    ('POST', '/api/rfqs/{rfq}/recommend', 'analyst'),
    ('POST', '/api/rfqs/{rfq}/confirm-vendor', 'analyst'),
    ('GET', '/api/opportunities', 'vendor'),
    ('GET', '/api/opportunities/{pub}', 'vendor'),
    ('GET', '/api/opportunities/{pub}/documents/doc', 'vendor'),
    ('POST', '/api/opportunities/{pub}/locations', 'vendor'),
    ('POST', '/api/opportunities/{pub}/route', 'vendor'),
    ('POST', '/api/opportunities/{pub}/estimates', 'vendor'),
    ('POST', '/api/opportunities/{pub}/quotation', 'vendor'),
    ('GET', '/api/contractor/quotations', 'vendor'),
    ('POST', '/api/pricing/refresh', 'vendor'),
    ('GET', '/api/admin/tables', 'admin'),
    ('GET', '/api/admin/tables/users', 'admin'),
    ('POST', '/api/admin/users/{user}/access', 'admin'),
    ('POST', '/api/admin/rfqs/{rfq}/archive', 'admin'),
]

# Analyst endpoints that load an RFQ by ID and must hide other analysts' RFQs.
OWNED_RFQ_ENDPOINTS = [(method, path) for method, path, role in ENDPOINTS if role == 'analyst' and '{rfq}' in path]


def call(client, method, path, json=None):
    if path.endswith('/documents') and method == 'POST':
        # File(...) is parsed before the handler runs; send a part so the
        # request reaches the access check instead of failing validation.
        return client.post(path, files={'files': ('a.pdf', b'%PDF-1.4', 'application/pdf')})
    if method == 'GET':
        return client.get(path)
    return client.post(path, json=VERSION if json is None else json)


def fill(path, rfq=FAKE, pub=FAKE, user=FAKE):
    return path.format(rfq=rfq, pub=pub, user=user)


def submit_offer(vendor, publication_id, amount='1000', delivery_date='2026-12-04', conditions=''):
    response = vendor.client.post(f'/api/opportunities/{publication_id}/quotation', json={
        'version': 0, 'finalize': True,
        'offer': {'amount_usd': amount, 'delivery_date': delivery_date, 'conditions': conditions}})
    assert response.status_code == 200, response.text
    return response.json()['quotation']


def rfq_version(analyst, rfq_id):
    response = analyst.client.get(f'/api/rfqs/{rfq_id}')
    assert response.status_code == 200, response.text
    return response.json()['version']


# --- Authentication -------------------------------------------------------


@pytest.mark.parametrize(('method', 'path', 'role'), ENDPOINTS + [('GET', '/api/me', None), ('POST', '/api/auth/logout', None)])
def test_protected_endpoints_require_sign_in(app, method, path, role):
    response = call(TestClient(app), method, fill(path))
    assert response.status_code == 401


def test_signup_cannot_create_admin_accounts(app, db):
    client = TestClient(app)
    for role in ['admin', 'superuser']:
        response = client.post('/api/auth/register', json={'username': 'mallory', 'password': 'x' * 12, 'role': role})
        assert response.status_code == 422
    with db.connect() as connection:
        assert connection.execute(select(store.users).where(store.users.c.username == 'mallory')).first() is None


def test_signup_defaults_to_analyst(app):
    response = TestClient(app).post('/api/auth/register', json={'username': 'newuser', 'password': 'x' * 12})
    assert response.status_code == 200
    assert response.json()['role'] == 'analyst'


def test_login_failure_does_not_reveal_whether_username_exists(app, make_user):
    make_user('alice', 'analyst')
    client = TestClient(app)
    wrong_password = client.post('/api/auth/login', json={'username': 'alice', 'password': 'wrong password!'})
    unknown_user = client.post('/api/auth/login', json={'username': 'nobody', 'password': 'wrong password!'})
    assert wrong_password.status_code == unknown_user.status_code == 401
    assert wrong_password.json() == unknown_user.json()


def test_repeated_sign_in_attempts_are_throttled(app):
    client = TestClient(app)
    codes = [client.post('/api/auth/login', json={'username': 'nobody', 'password': 'wrong password!'}).status_code
             for _ in range(11)]
    assert codes[:10] == [401] * 10
    assert codes[10] == 429


# --- Sessions and request forgery -----------------------------------------


def test_state_changes_require_the_session_csrf_token(make_user):
    analyst = make_user('alice', 'analyst')
    token = analyst.client.headers.pop('x-csrf-token')

    assert analyst.client.post('/api/rfqs', json={'title': 'No token'}).status_code == 403
    analyst.client.headers['x-csrf-token'] = '0' * 64
    assert analyst.client.post('/api/rfqs', json={'title': 'Wrong token'}).status_code == 403
    analyst.client.headers['x-csrf-token'] = token
    assert analyst.client.post('/api/rfqs', json={'title': 'Right token'}).status_code == 201


def test_csrf_token_is_bound_to_its_own_session(make_user):
    alice = make_user('alice', 'analyst')
    bob = make_user('bob', 'analyst')
    alice.client.headers['x-csrf-token'] = bob.csrf
    assert alice.client.post('/api/rfqs', json={'title': 'Borrowed token'}).status_code == 403


@pytest.mark.parametrize('headers', [{'origin': 'https://attacker.example'}, {'sec-fetch-site': 'cross-site'}])
def test_cross_site_state_changes_are_rejected(make_user, headers):
    analyst = make_user('alice', 'analyst')
    response = analyst.client.post('/api/rfqs', json={'title': 'Cross site'}, headers=headers)
    assert response.status_code == 403
    assert analyst.client.get('/api/rfqs').json() == []


def test_expired_session_is_rejected(make_user, db):
    analyst = make_user('alice', 'analyst')
    assert analyst.client.get('/api/me').status_code == 200
    with db.begin() as connection:
        connection.execute(store.sessions.update().where(store.sessions.c.user_id == analyst.id).values(expires=0))
    assert analyst.client.get('/api/me').status_code == 401


def test_logout_revokes_the_session_token_server_side(app, make_user):
    analyst = make_user('alice', 'analyst')
    token = analyst.client.cookies.get('rfq_session')
    assert analyst.client.post('/api/auth/logout').status_code == 200

    replay = TestClient(app)
    replay.cookies.set('rfq_session', token)
    assert replay.get('/api/me').status_code == 401


# --- Roles ----------------------------------------------------------------


@pytest.mark.parametrize('acting_role', ['analyst', 'vendor', 'admin'])
def test_each_role_is_refused_other_roles_endpoints(make_user, acting_role):
    user = make_user('actor', acting_role)
    for method, path, allowed in ENDPOINTS:
        if allowed == acting_role:
            continue
        response = call(user.client, method, fill(path))
        assert response.status_code == 403, (acting_role, method, path, response.text)


@pytest.mark.parametrize('acting_role', ['analyst', 'vendor', 'admin'])
def test_each_role_reaches_its_own_list_endpoint(make_user, acting_role):
    """Positive control for the role matrix above."""
    user = make_user('actor', acting_role)
    path = {'analyst': '/api/rfqs', 'vendor': '/api/opportunities', 'admin': '/api/admin/tables'}[acting_role]
    assert user.client.get(path).status_code == 200


# --- Analyst ownership ----------------------------------------------------


def test_analyst_cannot_see_or_act_on_another_analysts_rfq(make_user, seed_rfq, requirements):
    owner = make_user('alice', 'analyst')
    other = make_user('bob', 'analyst')
    rfq_id, _ = seed_rfq(owner, requirements)

    assert owner.client.get(f'/api/rfqs/{rfq_id}').status_code == 200
    assert [item['id'] for item in owner.client.get('/api/rfqs').json()] == [rfq_id]

    assert other.client.get('/api/rfqs').json() == []
    for method, path in OWNED_RFQ_ENDPOINTS:
        response = call(other.client, method, fill(path, rfq=rfq_id))
        # 404 rather than 403, so the response does not confirm the RFQ exists.
        assert response.status_code == 404, (method, path, response.text)


def test_analyst_cannot_read_competing_analysts_quotations(make_user, seed_rfq, requirements):
    owner = make_user('alice', 'analyst')
    other = make_user('bob', 'analyst')
    vendor = make_user('vendor1', 'vendor')
    rfq_id, publication_id = seed_rfq(owner, requirements)
    other_rfq, _ = seed_rfq(other, requirements, publish=False)
    submit_offer(vendor, publication_id)

    assert len(owner.client.get(f'/api/rfqs/{rfq_id}').json()['quotations']) == 1
    assert other.client.get(f'/api/rfqs/{other_rfq}').json()['quotations'] == []


def test_two_analysts_may_use_the_same_rfq_title(make_user):
    alice = make_user('alice', 'analyst')
    bob = make_user('bob', 'analyst')
    assert alice.client.post('/api/rfqs', json={'title': 'Shared title'}).status_code == 201
    assert bob.client.post('/api/rfqs', json={'title': 'Shared title'}).status_code == 201


# --- Vendor privacy -------------------------------------------------------


def test_vendor_sees_only_its_own_quotation(make_user, seed_rfq, requirements):
    analyst = make_user('alice', 'analyst')
    first = make_user('vendor1', 'vendor')
    second = make_user('vendor2', 'vendor')
    _, publication_id = seed_rfq(analyst, requirements)
    submit_offer(first, publication_id, amount='1234.56', conditions='Liftgate included')

    own = first.client.get(f'/api/opportunities/{publication_id}').json()['quotation']
    assert own['offer']['amount_usd'] == '1234.56'

    view = second.client.get(f'/api/opportunities/{publication_id}')
    assert view.status_code == 200
    assert view.json()['quotation'] == {'version': 0, 'status': 'draft', 'offer': {}, 'estimates': []}
    assert '1234.56' not in view.text and 'Liftgate' not in view.text and 'vendor1' not in view.text

    assert len(first.client.get('/api/contractor/quotations').json()) == 1
    assert second.client.get('/api/contractor/quotations').json() == []


def test_vendor_cannot_overwrite_another_vendors_submission(make_user, seed_rfq, requirements):
    analyst = make_user('alice', 'analyst')
    first = make_user('vendor1', 'vendor')
    second = make_user('vendor2', 'vendor')
    _, publication_id = seed_rfq(analyst, requirements)
    submit_offer(first, publication_id, amount='1000')

    # The first vendor's quotation is at version 1; the second vendor has none.
    hijack = second.client.post(f'/api/opportunities/{publication_id}/quotation', json={
        'version': 1, 'finalize': True, 'offer': {'amount_usd': '1', 'delivery_date': '2026-12-04', 'conditions': ''}})
    assert hijack.status_code == 409

    submit_offer(second, publication_id, amount='900')
    assert first.client.get(f'/api/opportunities/{publication_id}').json()['quotation']['offer']['amount_usd'] == '1000.00'


def test_published_view_omits_internal_fields(make_user, seed_rfq, requirements):
    analyst = make_user('alice', 'analyst')
    vendor = make_user('vendor1', 'vendor')
    _, publication_id = seed_rfq(analyst, requirements)

    rfq = vendor.client.get(f'/api/opportunities/{publication_id}').json()['rfq']
    for field in ['confirmed_file', 'confirmed_sha256', 'fingerprint', 'owner']:
        assert field not in rfq
    listing = vendor.client.get('/api/opportunities').json()
    assert [set(item) for item in listing] == [{'id', 'title', 'published_at', 'requirements_revision'}]


def test_closed_rfq_stays_visible_only_to_vendors_who_bid(make_user, seed_rfq, requirements):
    analyst = make_user('alice', 'analyst')
    bidder = make_user('vendor1', 'vendor')
    bystander = make_user('vendor2', 'vendor')
    rfq_id, publication_id = seed_rfq(analyst, requirements)
    submit_offer(bidder, publication_id)

    closed = analyst.client.post(f'/api/rfqs/{rfq_id}/close', json={'version': rfq_version(analyst, rfq_id)})
    assert closed.status_code == 200, closed.text

    assert bystander.client.get(f'/api/opportunities/{publication_id}').status_code == 404
    assert bystander.client.get('/api/opportunities').json() == []
    assert bidder.client.get(f'/api/opportunities/{publication_id}').status_code == 200


def test_archived_rfq_is_hidden_from_vendors_and_owner(make_user, seed_rfq, requirements):
    analyst = make_user('alice', 'analyst')
    vendor = make_user('vendor1', 'vendor')
    administrator = make_user('root', 'admin')
    rfq_id, publication_id = seed_rfq(analyst, requirements)
    submit_offer(vendor, publication_id)

    archived = administrator.client.post(f'/api/admin/rfqs/{rfq_id}/archive',
                                         json={'archived': True, 'version': rfq_version(analyst, rfq_id)})
    assert archived.status_code == 200, archived.text

    assert vendor.client.get(f'/api/opportunities/{publication_id}').status_code == 404
    assert vendor.client.get('/api/opportunities').json() == []
    assert vendor.client.get('/api/contractor/quotations').json() == []
    assert analyst.client.get(f'/api/rfqs/{rfq_id}').status_code == 404


def test_vendor_decision_notifications_are_private(make_user, seed_rfq, requirements):
    analyst = make_user('alice', 'analyst')
    winner = make_user('vendor1', 'vendor')
    loser = make_user('vendor2', 'vendor')
    rfq_id, publication_id = seed_rfq(analyst, requirements)
    winning = submit_offer(winner, publication_id, amount='1500', delivery_date='2026-12-03')
    losing = submit_offer(loser, publication_id, amount='1100', delivery_date='2026-12-05')

    compared = analyst.client.post(f'/api/rfqs/{rfq_id}/compare', json={
        'version': rfq_version(analyst, rfq_id), 'quotation_ids': [winning['id'], losing['id']]})
    assert compared.status_code == 200, compared.text
    confirmed = analyst.client.post(f'/api/rfqs/{rfq_id}/confirm-vendor', json={
        'version': compared.json()['version'], 'quotation_id': winning['id']})
    assert confirmed.status_code == 200, confirmed.text

    for vendor, expected, other in [(winner, 'selected', losing), (loser, 'not_selected', winning)]:
        [summary] = vendor.client.get('/api/contractor/quotations').json()
        assert summary['decision']['status'] == expected
        detail = vendor.client.get(f'/api/opportunities/{publication_id}')
        assert detail.json()['quotation']['decision']['status'] == expected
        # A vendor learns its own outcome, not the competing offer or vendor.
        assert other['id'] not in detail.text and other['offer']['amount_usd'] not in detail.text
        assert 'quotation_id' not in summary['decision']


# --- Admin ----------------------------------------------------------------


@pytest.mark.parametrize('table', ['users', 'sessions'])
def test_admin_table_view_hides_secrets(make_user, table):
    administrator = make_user('root', 'admin')
    make_user('alice', 'analyst')
    response = administrator.client.get(f'/api/admin/tables/{table}')
    assert response.status_code == 200
    columns = set(response.json()['columns'])
    assert not columns & {'password_hash', 'token_hash', 'csrf'}
    assert all(not set(row) & {'password_hash', 'token_hash', 'csrf'} for row in response.json()['rows'])


def test_admin_rejects_unknown_tables(make_user):
    administrator = make_user('root', 'admin')
    assert administrator.client.get('/api/admin/tables/sqlite_master').status_code == 404


def test_disabling_an_account_ends_its_sessions_and_blocks_sign_in(app, make_user):
    administrator = make_user('root', 'admin')
    vendor = make_user('vendor1', 'vendor')

    response = administrator.client.post(f'/api/admin/users/{vendor.id}/access', json={'active': False, 'previous_active': True})
    assert response.status_code == 200, response.text

    assert vendor.client.get('/api/me').status_code == 401
    login = TestClient(app).post('/api/auth/login', json={'username': 'vendor1', 'password': 'correct horse battery staple'})
    assert login.status_code == 401


def test_reenabled_account_can_sign_in_again(app, make_user):
    administrator = make_user('root', 'admin')
    vendor = make_user('vendor1', 'vendor')
    path = f'/api/admin/users/{vendor.id}/access'
    assert administrator.client.post(path, json={'active': False, 'previous_active': True}).status_code == 200

    response = administrator.client.post(path, json={'active': True, 'previous_active': False})
    assert response.status_code == 200, response.text
    login = TestClient(app).post('/api/auth/login', json={'username': 'vendor1', 'password': 'correct horse battery staple'})
    assert login.status_code == 200


def test_admin_accounts_cannot_be_disabled_through_the_api(make_user):
    administrator = make_user('root', 'admin')
    second = make_user('root2', 'admin')
    for target in [administrator.id, second.id]:
        response = administrator.client.post(f'/api/admin/users/{target}/access', json={'active': False, 'previous_active': True})
        assert response.status_code == 422
    assert second.client.get('/api/me').status_code == 200


def test_admin_actions_are_audited(make_user, db):
    administrator = make_user('root', 'admin')
    vendor = make_user('vendor1', 'vendor')
    administrator.client.post(f'/api/admin/users/{vendor.id}/access', json={'active': False, 'previous_active': True})
    with db.connect() as connection:
        actions = connection.execute(select(store.admin_events.c.action, store.admin_events.c.actor,
                                            store.admin_events.c.target_id)).all()
    assert ('disable_user', administrator.id, vendor.id) in actions
