from conftest import login


def test_health_needs_no_token(client):
    assert client.get("/healthz").json() == {"status": "ok"}


def test_token_issued_for_good_password(client):
    r = client.post("/v1/auth/token", json={"username": "stock-tester", "password": "stock-pass-1"})
    assert r.status_code == 200
    body = r.json()
    assert body["token_type"] == "bearer"
    assert len(body["access_token"]) >= 20


def test_wrong_password_is_401(client):
    r = client.post("/v1/auth/token", json={"username": "stock-tester", "password": "nope"})
    assert r.status_code == 401


def test_unknown_user_is_401_with_same_message(client):
    r = client.post("/v1/auth/token", json={"username": "nobody", "password": "x"})
    assert r.status_code == 401
    assert r.json()["detail"] == "wrong username or password"


def test_missing_token_is_401(client):
    r = client.get("/v1/retail-stock/records")
    assert r.status_code == 401
    assert r.headers["WWW-Authenticate"] == "Bearer"


def test_invalid_token_is_401(client):
    r = client.get("/v1/retail-stock/records", headers={"Authorization": "Bearer not-a-token"})
    assert r.status_code == 401


def test_token_for_other_scheme_is_401(client):
    r = client.get("/v1/retail-stock/records", headers={"Authorization": "Basic abc"})
    assert r.status_code == 401


def test_user_without_vertical_gets_403(client):
    headers = login(client, "field-tester", "field-pass-1")
    r = client.get("/v1/retail-stock/records", headers=headers)
    assert r.status_code == 403


def test_user_with_several_verticals_can_read_each(client, ops_headers):
    for slug in ("retail-stock", "field-jobs", "class-bookings"):
        assert client.get(f"/v1/{slug}/records", headers=ops_headers).status_code == 200
