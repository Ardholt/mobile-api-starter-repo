"""Turn openapi.json into a Postman v2.1 collection with a bearer token variable.

Usage (from the repo root): python scripts/build_postman.py
Request bodies use placeholder values taken from each schema's field types.
"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCHEMA = "https://schema.getpostman.com/json/collection/v2.1.0/collection.json"
PLACEHOLDER = {"string": "text", "integer": 1, "boolean": True, "number": 1.0}


def resolve(schema: dict, spec: dict) -> dict:
    if "$ref" in schema:
        return spec["components"]["schemas"][schema["$ref"].rsplit("/", 1)[-1]]
    return schema


def placeholder(schema: dict, spec: dict):
    schema = resolve(schema, spec)
    if "anyOf" in schema:
        schema = next((s for s in schema["anyOf"] if s.get("type") != "null"), {})
    if schema.get("type") == "object" or "properties" in schema:
        return {k: placeholder(v, spec) for k, v in schema.get("properties", {}).items()}
    if "enum" in schema:
        return schema["enum"][0]
    return PLACEHOLDER.get(schema.get("type"))


def body_for(path: str, method: str, op: dict, spec: dict):
    if "requestBody" not in op:
        return None
    ref = op["requestBody"]["content"]["application/json"]["schema"]
    if path == "/v1/auth/token":
        value = {"username": "field-tester", "password": "field-pass-1"}
    else:
        value = placeholder(ref, spec)
        value["base_version"] = None
    return {"mode": "raw", "raw": json.dumps(value, indent=2),
            "options": {"raw": {"language": "json"}}}


def main() -> None:
    spec = json.loads((ROOT / "openapi.json").read_text(encoding="utf-8"))
    items = []
    for path, methods in spec["paths"].items():
        for method, op in methods.items():
            headers = [{"key": "Accept", "value": "application/json"}]
            if method == "put":
                headers.append({"key": "Idempotency-Key", "value": "{{$guid}}"})
            needs_token = path.startswith("/v1/") and path != "/v1/auth/token"
            auth = ({"type": "bearer", "bearer": [{"key": "token", "value": "{{access_token}}", "type": "string"}]}
                    if needs_token else {"type": "noauth"})
            pm_path = path.replace("{", "{{").replace("}", "}}")
            req = {"method": method.upper(), "header": headers,
                   "url": {"raw": "{{base_url}}" + pm_path, "host": ["{{base_url}}"],
                           "path": [p for p in pm_path.split("/") if p]},
                   "auth": auth}
            body = body_for(path, method, op, spec)
            if body:
                req["body"] = body
            items.append({"name": op["operationId"], "request": req})
    collection = {
        "info": {"name": spec["info"]["title"], "description": spec["info"]["description"], "schema": SCHEMA},
        "variable": [{"key": "base_url", "value": "http://127.0.0.1:8000"},
                     {"key": "access_token", "value": ""},
                     {"key": "record_id", "value": "stk-001"}],
        "item": items,
    }
    (ROOT / "postman_collection.json").write_text(json.dumps(collection, indent=2) + "\n", encoding="utf-8")
    print(f"wrote postman_collection.json: {len(items)} requests")


if __name__ == "__main__":
    main()
