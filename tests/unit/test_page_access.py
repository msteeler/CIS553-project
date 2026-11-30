from fastapi.testclient import TestClient
import pytest

from web.app import create_app


@pytest.fixture
def client(tmp_path):
    database = tmp_path / "shipquote.sqlite3"
    app = create_app(data_dir=tmp_path, database_url=f"sqlite:///{database}")
    with TestClient(app) as test_client:
        yield test_client


def register(client, username, role):
    response = client.post(
        "/api/auth/register",
        json={
            "username": username,
            "password": "correct-horse-battery-123",
            "role": role,
        },
    )
    assert response.status_code == 200


def test_unauthenticated_workspace_request_redirects_before_serving_page(client):
    response = client.get("/dashboard.html", follow_redirects=False)

    assert response.status_code == 302
    assert response.headers["location"] == "/login.html"
    assert "RFQ history" not in response.text


def test_user_with_wrong_role_gets_forbidden_page(client):
    register(client, "vendor_user", "vendor")

    response = client.get("/dashboard.html")

    assert response.status_code == 403
    assert "<h1>403 Forbidden</h1>" in response.text


def test_user_with_required_role_receives_workspace(client):
    register(client, "analyst_user", "analyst")

    response = client.get("/dashboard.html")

    assert response.status_code == 200
    assert "Analyst workspace" in response.text
