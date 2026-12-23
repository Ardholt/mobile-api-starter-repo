"""In-memory store: records per vertical, users, tokens and the idempotency table.

Everything lives in one process behind one lock. It is a starter, not a database.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import secrets
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


class CursorError(ValueError):
    """Raised when a pagination cursor is not one this API issued."""


def encode_cursor(after_id: str) -> str:
    raw = json.dumps({"after": after_id}, separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode_cursor(cursor: str) -> str:
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded.encode()))
        after = payload["after"]
    except (binascii.Error, ValueError, KeyError, TypeError) as exc:
        raise CursorError("invalid cursor") from exc
    if not isinstance(after, str):
        raise CursorError("invalid cursor")
    return after


def paginate(ids: list[str], cursor: str | None, limit: int) -> tuple[list[str], str | None]:
    """Return one page of ids sorted by id, plus the cursor for the next page."""
    ordered = sorted(ids)
    start = 0
    if cursor is not None:
        after = decode_cursor(cursor)
        start = next((i for i, rid in enumerate(ordered) if rid > after), len(ordered))
    page = ordered[start:start + limit]
    more = start + limit < len(ordered)
    return page, (encode_cursor(page[-1]) if more and page else None)


def canonical(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str)


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


@dataclass
class User:
    username: str
    password: str
    verticals: frozenset[str]


@dataclass
class Stored:
    version: int
    data: dict[str, Any]


@dataclass
class Store:
    users: dict[str, User] = field(default_factory=dict)
    tokens: dict[str, str] = field(default_factory=dict)  # token -> username
    records: dict[str, dict[str, Stored]] = field(default_factory=dict)  # slug -> id -> Stored
    idempotency: dict[tuple[str, str], tuple[str, int, Any]] = field(default_factory=dict)
    lock: threading.RLock = field(default_factory=threading.RLock)

    @classmethod
    def from_fixtures(cls, fixtures: Path, slugs: list[str]) -> "Store":
        store = cls()
        for row in load_json(fixtures / "users.json")["users"]:
            store.users[row["username"]] = User(row["username"], row["password"], frozenset(row["verticals"]))
        for slug in slugs:
            seed = load_json(fixtures / "verticals" / f"{slug}.json")
            store.records[slug] = {
                row["id"]: Stored(version=1, data=row["data"]) for row in seed["records"]
            }
        return store

    def check_password(self, username: str, password: str) -> bool:
        user = self.users.get(username)
        if user is None:
            return False
        return hmac.compare_digest(user.password.encode(), password.encode())

    def issue_token(self, username: str) -> str:
        token = secrets.token_urlsafe(24)
        with self.lock:
            self.tokens[token] = username
        return token

    def user_for_token(self, token: str) -> User | None:
        with self.lock:
            username = self.tokens.get(token)
        return self.users.get(username) if username else None


def fingerprint(method: str, path: str, body: Any) -> str:
    return hashlib.sha256(canonical({"m": method, "p": path, "b": body}).encode()).hexdigest()
