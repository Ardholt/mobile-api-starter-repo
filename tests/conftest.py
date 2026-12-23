from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import create_app

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture()
def app():
    return create_app(ROOT / "fixtures")


@pytest.fixture()
def client(app):
    with TestClient(app) as c:
        yield c


def login(client, username, password):
    r = client.post("/v1/auth/token", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


@pytest.fixture()
def ops_headers(client):
    return login(client, "ops-tester", "ops-pass-1")


@pytest.fixture()
def stock_headers(client):
    return login(client, "stock-tester", "stock-pass-1")
