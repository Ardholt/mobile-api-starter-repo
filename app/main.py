"""FastAPI application: token auth, per-vertical record routes, cursor pagination, idempotent writes.

Routes (all under /v1 except health and auth):
  POST /v1/auth/token                         username + password -> bearer token
  GET  /v1/{vertical}/records?limit&cursor    cursor-paginated list, sorted by id
  GET  /v1/{vertical}/records/{id}            one record
  PUT  /v1/{vertical}/records/{id}            create or update; needs Idempotency-Key; 409 on version conflict

Write semantics:
  * Idempotency-Key is scoped to the user. A repeat with the same key and the same body returns the stored
    response with Idempotent-Replayed: true. The same key with a different body is 422.
  * base_version is the version the client last saw (null to create). If the server version differs, or the
    record exists and the client asked to create, the answer is 409 with the server copy and nothing is written.
"""

from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Path as PathParam, Query, Request
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field, create_model

from .store import CursorError, Store, Stored, User, fingerprint, paginate

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
bearer = HTTPBearer(auto_error=False)


class StockItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sku: str = Field(min_length=1, max_length=32)
    title: str = Field(min_length=1, max_length=120)
    qty: int = Field(ge=0)
    price_pence: int = Field(ge=0)


class FieldJob(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=120)
    site: str = Field(min_length=1, max_length=200)
    status: Literal["open", "in_progress", "done"]
    engineer: str | None = None


class ClassBooking(BaseModel):
    model_config = ConfigDict(extra="forbid")
    class_name: str = Field(min_length=1, max_length=120)
    starts_at: str = Field(description="Local start time, ISO 8601 without offset.")
    seats_total: int = Field(ge=1)
    seats_booked: int = Field(ge=0)
    status: Literal["scheduled", "full", "cancelled"]


# slug -> (data model, human name used in OpenAPI schema names)
VERTICALS: dict[str, tuple[type[BaseModel], str]] = {
    "retail-stock": (StockItem, "RetailStock"),
    "field-jobs": (FieldJob, "FieldJob"),
    "class-bookings": (ClassBooking, "ClassBooking"),
}


class Token(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"


class Credentials(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)


class Health(BaseModel):
    status: Literal["ok"]


class ConflictBody(BaseModel):
    error: Literal["conflict"]
    server: dict[str, Any] | None = Field(description="The server copy of the record, or null if it does not exist.")


def create_app(fixtures: Path = FIXTURES) -> FastAPI:
    app = FastAPI(
        title="Mobile sync API starter",
        version="0.1.0",
        description="Token auth, cursor pagination and idempotent, conflict-aware record writes for a mobile client.",
    )
    store = Store.from_fixtures(fixtures, list(VERTICALS))
    app.state.store = store

    def current_user(creds: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]) -> User:
        if creds is None or creds.scheme.lower() != "bearer":
            raise HTTPException(401, "missing bearer token", headers={"WWW-Authenticate": "Bearer"})
        user = store.user_for_token(creds.credentials)
        if user is None:
            raise HTTPException(401, "invalid token", headers={"WWW-Authenticate": "Bearer"})
        return user

    def allowed(slug: str, user: User) -> None:
        if slug not in user.verticals:
            raise HTTPException(403, f"no access to {slug}")

    @app.get("/healthz", response_model=Health, tags=["ops"])
    def healthz() -> Health:
        return Health(status="ok")

    @app.post("/v1/auth/token", response_model=Token, tags=["auth"],
              responses={401: {"description": "wrong username or password"}})
    def issue_token(body: Credentials) -> Token:
        if not store.check_password(body.username, body.password):
            raise HTTPException(401, "wrong username or password")
        return Token(access_token=store.issue_token(body.username))

    for slug, (data_model, name) in VERTICALS.items():
        _register_vertical(app, store, slug, data_model, name, current_user, allowed)

    return app


def _register_vertical(app: FastAPI, store: Store, slug: str, data_model: type[BaseModel], name: str,
                       current_user: Any, allowed: Any) -> None:
    RecordOut = create_model(f"{name}Record", id=(str, ...), version=(int, ...), data=(data_model, ...))
    PageOut = create_model(f"{name}Page", items=(list[RecordOut], ...), next_cursor=(str | None, None))
    WriteIn = create_model(f"{name}Write", base_version=(int | None, Field(None, ge=1)), data=(data_model, ...))
    tag = slug

    def to_out(rid: str, stored: Any) -> Any:
        return RecordOut(id=rid, version=stored.version, data=data_model(**stored.data))

    @app.get(f"/v1/{slug}/records", response_model=PageOut, tags=[tag], operation_id=f"list_{name}_records")
    def list_records(user: Annotated[User, Depends(current_user)],
                     limit: Annotated[int, Query(ge=1, le=100)] = 20,
                     cursor: Annotated[str | None, Query(max_length=200)] = None) -> Any:
        allowed(slug, user)
        with store.lock:
            table = store.records[slug]
            try:
                ids, next_cursor = paginate(list(table), cursor, limit)
            except CursorError:
                raise HTTPException(400, "invalid cursor")
            items = [to_out(rid, table[rid]) for rid in ids]
        return PageOut(items=items, next_cursor=next_cursor)

    @app.get(f"/v1/{slug}/records/{{record_id}}", response_model=RecordOut, tags=[tag],
              operation_id=f"get_{name}_record", responses={404: {"description": "no such record"}})
    def get_record(record_id: str, user: Annotated[User, Depends(current_user)]) -> Any:
        allowed(slug, user)
        with store.lock:
            stored = store.records[slug].get(record_id)
            if stored is None:
                raise HTTPException(404, "no such record")
            return to_out(record_id, stored)

    @app.put(f"/v1/{slug}/records/{{record_id}}", tags=[tag], operation_id=f"put_{name}_record",
             response_model=RecordOut,
             responses={
                 201: {"model": RecordOut, "description": "created"},
                 409: {"model": ConflictBody, "description": "version conflict; nothing written"},
                 422: {"description": "Idempotency-Key reused with a different body"},
             })
    def put_record(record_id: Annotated[str, PathParam(min_length=1, max_length=64)], body: WriteIn,
                   request: Request, user: Annotated[User, Depends(current_user)],
                   idempotency_key: Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=128)]) -> Any:
        allowed(slug, user)
        payload = body.model_dump(mode="json")
        fp = fingerprint("PUT", request.url.path, payload)
        key = (user.username, idempotency_key)
        with store.lock:
            seen = store.idempotency.get(key)
            if seen is not None:
                seen_fp, status, stored_body = seen
                if seen_fp != fp:
                    return JSONResponse({"detail": "Idempotency-Key reused with a different body"}, status_code=422)
                return JSONResponse(stored_body, status_code=status, headers={"Idempotent-Replayed": "true"})

            table = store.records[slug]
            current = table.get(record_id)
            base = body.base_version
            if current is None and base is None:
                table[record_id] = Stored(version=1, data=payload["data"])
                status, out = 201, to_out(record_id, table[record_id]).model_dump(mode="json")
            elif current is None or current.version != base:
                server = None if current is None else to_out(record_id, current).model_dump(mode="json")
                status, out = 409, {"error": "conflict", "server": server}
            else:
                current.version += 1
                current.data = payload["data"]
                status, out = 200, to_out(record_id, current).model_dump(mode="json")
            store.idempotency[key] = (fp, status, out)
        return JSONResponse(out, status_code=status)


app = create_app()
