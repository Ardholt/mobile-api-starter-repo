import json
from pathlib import Path

from app.main import VERTICALS

ROOT = Path(__file__).resolve().parent.parent


def test_committed_openapi_matches_the_running_app(client):
    live = client.get("/openapi.json").json()
    committed = json.loads((ROOT / "openapi.json").read_text(encoding="utf-8"))
    assert committed == live


def test_every_operation_has_a_unique_id(client):
    spec = client.get("/openapi.json").json()
    ids = [op["operationId"] for methods in spec["paths"].values() for op in methods.values()]
    assert len(ids) == len(set(ids)) > 0


def test_postman_collection_has_one_request_per_operation(client):
    spec = client.get("/openapi.json").json()
    operations = sum(len(methods) for methods in spec["paths"].values())
    collection = json.loads((ROOT / "postman_collection.json").read_text(encoding="utf-8"))
    names = [item["name"] for item in collection["item"]]
    assert len(names) == operations
    assert collection["info"]["schema"].endswith("v2.1.0/collection.json")


def test_fixtures_validate_against_their_models(app):
    fixtures = ROOT / "fixtures" / "verticals"
    for slug, (model, _name) in VERTICALS.items():
        seed = json.loads((fixtures / f"{slug}.json").read_text(encoding="utf-8"))
        ids = [row["id"] for row in seed["records"]]
        assert len(ids) == len(set(ids)) >= 4, slug
        for row in seed["records"]:
            model(**row["data"])


def test_three_verticals_are_registered():
    assert set(VERTICALS) == {"retail-stock", "field-jobs", "class-bookings"}
