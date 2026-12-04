"""Credentials for the proof 0B spike (overview §4 Webview security, §8 Grants).

* Webview bearers: short-lived, issued over the native socket to the shell, rotated on every attach (a new
  bootstrap for the same attach key revokes the previous bearers). Held in memory: they die with the epoch.
* Stream tickets: single use, 30 s, bound to instance, epoch, scopes, origin and the issuing bearer.
  Consumed atomically (pop under a lock) BEFORE the WebSocket upgrade.
* MCP grants: the principal is the stable client id, never the token. Tokens are stored hashed in app.db.
  Rotation issues a new token and revokes the old one after a grace period; revocation revokes all tokens.
Secrets are only ever compared and stored as SHA-256 digests and never logged.
"""

from __future__ import annotations

import contextlib
import hashlib
import secrets
import sqlite3
import threading
import time

BEARER_TTL = 15 * 60
TICKET_TTL = 30
WEBVIEW_SCOPES = ("workspace:read", "workspace:write", "stream:status")


def digest(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


class Credentials:
    def __init__(self, instance: str, epoch: str, expected_origins: list[str], db_factory):
        self.instance, self.epoch, self.expected_origins = instance, epoch, list(expected_origins)
        self._db = db_factory
        self._lock = threading.Lock()
        self._bearers: dict[str, dict] = {}   # digest -> record
        self._tickets: dict[str, dict] = {}   # digest -> record

    @staticmethod
    def init_db(c):
        c.execute("""CREATE TABLE IF NOT EXISTS grants(client TEXT PRIMARY KEY, scopes TEXT NOT NULL,
                     created REAL NOT NULL, revoked_at REAL)""")
        c.execute("""CREATE TABLE IF NOT EXISTS grant_tokens(token_digest TEXT PRIMARY KEY,
                     client TEXT NOT NULL REFERENCES grants(client), created REAL NOT NULL,
                     not_after REAL, revoked_at REAL)""")

    # ------------------------------------------------------------------ webview bearers
    def issue_bearer(self, attach_key: str) -> tuple[str, dict]:
        token = secrets.token_urlsafe(32)
        now = time.time()
        rec = {"id": secrets.token_hex(6), "attach_key": attach_key, "issued": now, "expires": now + BEARER_TTL,
               "revoked": None, "scopes": list(WEBVIEW_SCOPES)}
        with self._lock:
            rotated = 0
            for r in self._bearers.values():           # rotation on (re)attach
                if r["attach_key"] == attach_key and r["revoked"] is None:
                    r["revoked"] = now
                    rotated += 1
            self._prune_locked()
            self._bearers[digest(token)] = rec
        return token, {**rec, "rotated_previous": rotated}

    def check_bearer(self, token: str | None) -> dict | None:
        if not token:
            return None
        with self._lock:
            rec = self._bearers.get(digest(token))
            if rec is None or rec["revoked"] is not None or time.time() >= rec["expires"]:
                return None
            return dict(rec)

    def bearer_valid(self, bearer_id: str) -> bool:
        now = time.time()
        with self._lock:   # issue_bearer runs in the threadpool; never iterate while it inserts (review #4)
            return any(r["id"] == bearer_id and r["revoked"] is None and now < r["expires"]
                       for r in self._bearers.values())

    def _prune_locked(self) -> None:
        """Drop expired or long-revoked bearers and expired tickets so the stores stay bounded."""
        now = time.time()
        for k in [k for k, r in self._bearers.items()
                  if now >= r["expires"] or (r["revoked"] is not None and now - r["revoked"] > 60)]:
            del self._bearers[k]
        for k in [k for k, t in self._tickets.items() if now >= t["expires"]]:
            del self._tickets[k]

    # ------------------------------------------------------------------ stream tickets
    def issue_ticket(self, bearer: dict, scopes: list[str], origin: str) -> tuple[str, dict]:
        token = secrets.token_urlsafe(24)
        rec = {"instance": self.instance, "epoch": self.epoch, "scopes": list(scopes), "origin": origin,
               "bearer_id": bearer["id"], "expires": time.time() + TICKET_TTL}
        with self._lock:
            self._prune_locked()
            self._tickets[digest(token)] = rec
        return token, rec

    def peek_ticket(self, token: str) -> dict | None:
        with self._lock:
            rec = self._tickets.get(digest(token))
            return dict(rec) if rec else None

    def consume_ticket(self, token: str) -> dict | None:
        """Atomic single use: the first caller gets the record, every later caller gets None."""
        with self._lock:
            return self._tickets.pop(digest(token), None)

    # ------------------------------------------------------------------ MCP grants
    def create_grant(self, client: str, scopes: list[str]) -> str:
        token = secrets.token_urlsafe(32)
        now = time.time()
        with contextlib.closing(self._db()) as c, c:
            c.execute("BEGIN IMMEDIATE")
            c.execute("INSERT INTO grants(client, scopes, created, revoked_at) VALUES (?,?,?,NULL) "
                      "ON CONFLICT(client) DO UPDATE SET scopes=excluded.scopes, revoked_at=NULL",
                      (client, ",".join(scopes), now))
            c.execute("UPDATE grant_tokens SET revoked_at=? WHERE client=? AND revoked_at IS NULL", (now, client))
            c.execute("INSERT INTO grant_tokens VALUES (?,?,?,NULL,NULL)", (digest(token), client, now))
        return token

    def rotate_grant(self, client: str, grace: float) -> str | None:
        now = time.time()
        token = secrets.token_urlsafe(32)
        with contextlib.closing(self._db()) as c, c:
            c.execute("BEGIN IMMEDIATE")
            row = c.execute("SELECT revoked_at FROM grants WHERE client=?", (client,)).fetchone()
            if row is None or row[0] is not None:
                return None
            c.execute("UPDATE grant_tokens SET not_after=? WHERE client=? AND revoked_at IS NULL AND not_after IS NULL",
                      (now + grace, client))
            c.execute("INSERT INTO grant_tokens VALUES (?,?,?,NULL,NULL)", (digest(token), client, now))
        return token

    def revoke_grant(self, client: str) -> bool:
        now = time.time()
        with contextlib.closing(self._db()) as c, c:
            c.execute("BEGIN IMMEDIATE")
            n = c.execute("UPDATE grants SET revoked_at=? WHERE client=? AND revoked_at IS NULL", (now, client)).rowcount
            c.execute("UPDATE grant_tokens SET revoked_at=? WHERE client=? AND revoked_at IS NULL", (now, client))
        return n == 1

    def check_grant(self, token: str | None) -> dict | None:
        """Principal for a grant token, or None if unknown, revoked or past its rotation grace."""
        if not token:
            return None
        with contextlib.closing(self._db()) as c:
            row = c.execute("""SELECT g.client, g.scopes, t.not_after, t.revoked_at, g.revoked_at
                               FROM grant_tokens t JOIN grants g ON g.client = t.client
                               WHERE t.token_digest = ?""", (digest(token),)).fetchone()
        if row is None:
            return None
        client, scopes, not_after, t_revoked, g_revoked = row
        if t_revoked is not None or g_revoked is not None or (not_after is not None and time.time() >= not_after):
            return None
        return {"principal": f"mcp:{client}", "client": client, "scopes": scopes.split(",") if scopes else []}

    def list_grants(self) -> list[dict]:
        with contextlib.closing(self._db()) as c:
            rows = c.execute("""SELECT g.client, g.scopes, g.created, g.revoked_at,
                                (SELECT COUNT(*) FROM grant_tokens t WHERE t.client=g.client AND t.revoked_at IS NULL
                                 AND (t.not_after IS NULL OR t.not_after > ?))
                                FROM grants g ORDER BY g.client""", (time.time(),)).fetchall()
        return [{"client": r[0], "principal": f"mcp:{r[0]}", "scopes": r[1].split(","), "created": r[2],
                 "revoked_at": r[3], "live_tokens": r[4]} for r in rows]


def open_db(path) -> sqlite3.Connection:
    c = sqlite3.connect(path, isolation_level=None, timeout=10, check_same_thread=False)
    try:
        if c.execute("PRAGMA journal_mode=WAL").fetchone()[0] != "wal":
            raise sqlite3.OperationalError("app.db requires WAL")
        c.execute("PRAGMA synchronous=FULL")
    except BaseException:
        c.close()
        raise
    return c
