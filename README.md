# Mobile API and sync client starter

A starter for a mobile app that works offline. It has two parts:

- **`app/`**: a typed REST API in FastAPI. It has token login, cursor pagination, and writes that are
  idempotent (a repeated request is never applied twice) and conflict-aware (a stale write gets a 409 with the
  server copy and nothing is written).
- **`mobile-client/`**: a TypeScript client core with no runtime dependencies. It has the API calls, an offline
  queue that survives a restart, replay of queued writes, and conflict handling. It is tested against the live
  API with Node's built-in test runner.

The data is invented. There are three small verticals in `fixtures/verticals/`: retail stock, field jobs and
studio class bookings. The store is in memory and is reset on each start.

No screens are included. This is the client core only. Nothing here has been run on a phone or in an emulator.

## Run it

Python 3.12 and Node 22 or later are needed.

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m pytest -q                 # API tests

cd mobile-client
npm ci
API_PYTHON=../.venv/bin/python npm test       # builds, then runs the client tests against a live API
```

Start the API by itself:

```sh
.venv/bin/python -m uvicorn app.main:app --port 8000
# then open http://127.0.0.1:8000/docs
```

Seed users are in `fixtures/users.json`. Each user can see only the verticals listed for them.

## Contract

- `openapi.json` is fetched from a running instance by `scripts/export_openapi.py`. A test checks that the
  committed file still matches the app.
- `postman_collection.json` is built from `openapi.json` by `scripts/build_postman.py`, with one request per
  operation, a bearer token variable and an `Idempotency-Key` header on every PUT.

### Writes

`PUT /v1/{vertical}/records/{id}` takes `{"base_version": int | null, "data": {...}}` and an `Idempotency-Key`
header.

| Situation | Response |
| --- | --- |
| New record, `base_version` null | 201, version 1 |
| `base_version` equals the current version | 200, version + 1 |
| Stale `base_version`, or create over an existing record | 409 with `{"error": "conflict", "server": ...}`; nothing written |
| Same key, same body, seen before | the stored response again, with `Idempotent-Replayed: true` |
| Same key, different body | 422 |

The idempotency key is scoped to the user.

### Pagination

`GET /v1/{vertical}/records?limit=1..100&cursor=` returns `{"items": [...], "next_cursor": ...}`, sorted by id.
The cursor is opaque. A cursor the API did not issue gets a 400.

## Client

`SyncEngine` (in `mobile-client/src/sync.ts`) keeps a local copy of the records. Each write applies locally and
goes into an `OpQueue`, which is saved to a key-value storage after each change. `flush()` sends the queue in
order with the op id as the idempotency key. It stops at the first network failure and keeps the rest. A 409
is passed to a resolver, which either keeps the server copy (the default) or retries with new data on top of
the server version. All the writes queued for that record are settled together: the resolver sees the latest
local data, and the older queued writes are not sent, so they cannot overwrite a change the client never saw.
A retry gets a new op id, because the same key with a different body is rejected.

## Layout

```
app/                  FastAPI app: main.py (routes and models), store.py (records, tokens, idempotency, cursors)
fixtures/             users and the three seed verticals
tests/                pytest: auth, pagination, sync writes, contract
scripts/              export_openapi.py, build_postman.py
openapi.json          generated from the running app
postman_collection.json
mobile-client/src/    api.ts, queue.ts, sync.ts, types.ts, index.ts
mobile-client/test/   node:test suites that start the API with uvicorn
ci-log.txt            output of one local run of both suites
```

## Limits

- Tested on Linux, locally, with Python 3.12 and Node 26. The CI workflow in `.github/workflows/ci.yml` has not
  been run on the hosted service.
- The store is in memory, and it is one process with one lock. There is no database, no migration and no
  real authentication beyond the seeded users (their passwords are plain text in the fixtures, for this
  starter only).
- Only the client core is included. Nothing was run on a device, in an emulator or with React Native or Expo.
- Batch sync endpoints, deletes and server push are not included. Clients pull by listing.

## Licence

MIT. See `LICENSE`.
