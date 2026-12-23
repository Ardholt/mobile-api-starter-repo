from conftest import login

NEW_STOCK = {"sku": "BAG-TOT-1", "title": "Canvas tote", "qty": 5, "price_pence": 1800}


def put(client, headers, slug, rid, body, key):
    return client.put(f"/v1/{slug}/records/{rid}", json=body,
                      headers={**headers, "Idempotency-Key": key})


def test_create_with_null_base_version_is_201(client, stock_headers):
    r = put(client, stock_headers, "retail-stock", "stk-100", {"base_version": None, "data": NEW_STOCK}, "k-create-1")
    assert r.status_code == 201
    assert r.json() == {"id": "stk-100", "version": 1, "data": NEW_STOCK}
    assert "Idempotent-Replayed" not in r.headers


def test_update_with_current_version_bumps_version(client, stock_headers):
    r = put(client, stock_headers, "retail-stock", "stk-001",
            {"base_version": 1, "data": {**NEW_STOCK, "sku": "CND-IVY-200", "qty": 40}}, "k-upd-1")
    assert r.status_code == 200
    assert r.json()["version"] == 2
    assert client.get("/v1/retail-stock/records/stk-001", headers=stock_headers).json()["data"]["qty"] == 40


def test_same_key_same_body_replays_without_applying_twice(client, stock_headers):
    body = {"base_version": None, "data": NEW_STOCK}
    first = put(client, stock_headers, "retail-stock", "stk-101", body, "k-replay")
    second = put(client, stock_headers, "retail-stock", "stk-101", body, "k-replay")
    assert first.status_code == second.status_code == 201
    assert second.headers["Idempotent-Replayed"] == "true"
    assert second.json() == first.json()
    assert client.get("/v1/retail-stock/records/stk-101", headers=stock_headers).json()["version"] == 1


def test_same_key_different_body_is_422(client, stock_headers):
    put(client, stock_headers, "retail-stock", "stk-102", {"base_version": None, "data": NEW_STOCK}, "k-clash")
    other = {**NEW_STOCK, "qty": 99}
    r = put(client, stock_headers, "retail-stock", "stk-102", {"base_version": None, "data": other}, "k-clash")
    assert r.status_code == 422
    assert "different body" in r.json()["detail"]


def test_idempotency_key_is_scoped_to_user(client, stock_headers, ops_headers):
    body = {"base_version": None, "data": NEW_STOCK}
    a = put(client, stock_headers, "retail-stock", "stk-103", body, "shared-key")
    b = put(client, ops_headers, "retail-stock", "stk-104", body, "shared-key")
    assert a.status_code == 201 and b.status_code == 201
    assert "Idempotent-Replayed" not in b.headers


def test_stale_base_version_is_409_with_server_copy_and_no_write(client, stock_headers):
    put(client, stock_headers, "retail-stock", "stk-001",
        {"base_version": 1, "data": {**NEW_STOCK, "sku": "CND-IVY-200", "qty": 41}}, "k-first")
    r = put(client, stock_headers, "retail-stock", "stk-001",
            {"base_version": 1, "data": {**NEW_STOCK, "sku": "CND-IVY-200", "qty": 0}}, "k-stale")
    assert r.status_code == 409
    body = r.json()
    assert body["error"] == "conflict"
    assert body["server"]["version"] == 2
    assert body["server"]["data"]["qty"] == 41
    assert client.get("/v1/retail-stock/records/stk-001", headers=stock_headers).json()["data"]["qty"] == 41


def test_create_over_existing_record_is_409(client, stock_headers):
    r = put(client, stock_headers, "retail-stock", "stk-002", {"base_version": None, "data": NEW_STOCK}, "k-dup")
    assert r.status_code == 409
    assert r.json()["server"]["id"] == "stk-002"


def test_update_of_missing_record_is_409_with_null_server(client, stock_headers):
    r = put(client, stock_headers, "retail-stock", "stk-999", {"base_version": 3, "data": NEW_STOCK}, "k-gone")
    assert r.status_code == 409
    assert r.json() == {"error": "conflict", "server": None}


def test_conflict_is_replayed_for_the_same_key(client, stock_headers):
    body = {"base_version": None, "data": NEW_STOCK}
    first = put(client, stock_headers, "retail-stock", "stk-002", body, "k-409-replay")
    second = put(client, stock_headers, "retail-stock", "stk-002", body, "k-409-replay")
    assert first.status_code == second.status_code == 409
    assert second.headers["Idempotent-Replayed"] == "true"


def test_missing_idempotency_key_is_422(client, stock_headers):
    r = client.put("/v1/retail-stock/records/stk-200", json={"base_version": None, "data": NEW_STOCK},
                   headers=stock_headers)
    assert r.status_code == 422


def test_invalid_data_is_422_and_nothing_is_stored(client, stock_headers):
    bad = {**NEW_STOCK, "qty": -1}
    r = put(client, stock_headers, "retail-stock", "stk-300", {"base_version": None, "data": bad}, "k-bad")
    assert r.status_code == 422
    assert client.get("/v1/retail-stock/records/stk-300", headers=stock_headers).status_code == 404


def test_extra_fields_are_rejected(client, stock_headers):
    bad = {**NEW_STOCK, "colour": "red"}
    r = put(client, stock_headers, "retail-stock", "stk-301", {"base_version": None, "data": bad}, "k-extra")
    assert r.status_code == 422


def test_field_job_status_must_be_known(client, ops_headers):
    job = {"title": "Boiler service", "site": "Flat 9", "status": "paused", "engineer": None}
    r = put(client, ops_headers, "field-jobs", "job-900", {"base_version": None, "data": job}, "k-status")
    assert r.status_code == 422


def test_write_to_vertical_without_access_is_403(client, stock_headers):
    job = {"title": "Boiler service", "site": "Flat 9", "status": "open", "engineer": None}
    r = put(client, stock_headers, "field-jobs", "job-901", {"base_version": None, "data": job}, "k-403")
    assert r.status_code == 403


def test_get_unknown_record_is_404(client, stock_headers):
    assert client.get("/v1/retail-stock/records/nope", headers=stock_headers).status_code == 404


def test_write_needs_token(client):
    r = client.put("/v1/retail-stock/records/stk-400", json={"base_version": None, "data": NEW_STOCK},
                   headers={"Idempotency-Key": "k-anon"})
    assert r.status_code == 401
