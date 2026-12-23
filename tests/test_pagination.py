import base64

import pytest

from app.store import decode_cursor, encode_cursor, paginate


def walk(client, headers, slug, limit):
    seen, cursor, pages = [], None, 0
    while True:
        params = {"limit": limit}
        if cursor:
            params["cursor"] = cursor
        r = client.get(f"/v1/{slug}/records", headers=headers, params=params)
        assert r.status_code == 200, r.text
        body = r.json()
        pages += 1
        seen += [item["id"] for item in body["items"]]
        cursor = body["next_cursor"]
        if cursor is None:
            return seen, pages


def test_walk_returns_every_record_once_in_id_order(client, ops_headers):
    seen, pages = walk(client, ops_headers, "retail-stock", limit=2)
    assert pages == 3
    assert seen == sorted(seen)
    assert len(seen) == len(set(seen)) == 6


def test_single_page_has_no_next_cursor(client, ops_headers):
    body = client.get("/v1/field-jobs/records", headers=ops_headers, params={"limit": 100}).json()
    assert body["next_cursor"] is None
    assert len(body["items"]) == 4


def test_default_limit_is_20(client, ops_headers):
    body = client.get("/v1/class-bookings/records", headers=ops_headers).json()
    assert len(body["items"]) == 4 and body["next_cursor"] is None


@pytest.mark.parametrize("limit", [0, 101])
def test_limit_out_of_range_is_422(client, ops_headers, limit):
    r = client.get("/v1/field-jobs/records", headers=ops_headers, params={"limit": limit})
    assert r.status_code == 422


def test_garbage_cursor_is_400(client, ops_headers):
    r = client.get("/v1/field-jobs/records", headers=ops_headers, params={"cursor": "%%%"})
    assert r.status_code == 400
    assert r.json()["detail"] == "invalid cursor"


def test_cursor_with_wrong_shape_is_400(client, ops_headers):
    not_a_dict = base64.urlsafe_b64encode(b"[1,2]").decode().rstrip("=")
    r = client.get("/v1/field-jobs/records", headers=ops_headers, params={"cursor": not_a_dict})
    assert r.status_code == 400


def test_cursor_round_trip():
    assert decode_cursor(encode_cursor("stk-009")) == "stk-009"


def test_paginate_empty_and_past_end():
    assert paginate([], None, 5) == ([], None)
    page, nxt = paginate(["a", "b"], encode_cursor("b"), 5)
    assert page == [] and nxt is None


def test_paginate_gives_cursor_only_when_more_remain():
    page, nxt = paginate(["a", "b", "c"], None, 2)
    assert page == ["a", "b"] and nxt is not None
    page2, nxt2 = paginate(["a", "b", "c"], nxt, 2)
    assert page2 == ["c"] and nxt2 is None
