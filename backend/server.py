#!/usr/bin/env python3
# Copyright (C) 2026 Lenik <vmcontacts@bodz.net>
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Cloud contacts API: users, per-user keys, and per-user SQLite libraries."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Optional
from urllib.parse import parse_qs, urlparse

_BACKEND = Path(__file__).resolve().parent
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

import remote as remote_mod
from remote import accept_websocket

FORMAT = "vmcontacts"
VERSION = 1
KINDS = ("groups", "routes", "accounts", "contacts", "forwards")
SECRET_SETTINGS = ("kdp_passphrase", "kdp_master", "cloud_key")
MAX_BODY = 16 * 1024 * 1024
SESSION_TTL = 7 * 24 * 3600
PBKDF2_ROUNDS = 200_000


def data_dir() -> Path:
    return Path(os.environ.get("DATA_DIR") or os.environ.get("VMCONTACTS_CLOUD_HOME") or "./data")


def web_dir() -> Optional[Path]:
    env = os.environ.get("WEB_DIR")
    if env:
        p = Path(env)
        return p if p.is_dir() else None
    here = Path(__file__).resolve().parent
    for cand in (here.parent / "web" / "dist", here.parent / "web", Path("/app/web")):
        if cand.is_dir() and (cand / "index.html").is_file():
            return cand
    return None


def hash_key(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def hash_password(password: str, salt: Optional[str] = None) -> str:
    salt = salt or secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), PBKDF2_ROUNDS)
    return f"pbkdf2${salt}${dk.hex()}"


def check_password(password: str, stored: str) -> bool:
    try:
        kind, salt, digest = stored.split("$", 2)
    except ValueError:
        return False
    if kind != "pbkdf2":
        return False
    got = hash_password(password, salt)
    return hmac.compare_digest(got, stored)


def empty_library() -> dict:
    return {
        "format": FORMAT,
        "version": VERSION,
        "groups": [],
        "routes": [],
        "accounts": [],
        "contacts": [],
        "forwards": [],
        "settings": {},
        "icons": {},
        "hosts": {},
    }


def strip_library(data: dict) -> dict:
    """Keep per-user contact secrets; drop only local desktop settings."""
    lib = empty_library()
    if not isinstance(data, dict):
        return lib
    for kind in KINDS:
        rows = data.get(kind) or []
        lib[kind] = [r for r in rows if isinstance(r, dict) and r.get("id")]
    settings = dict(data.get("settings") or {})
    for k in SECRET_SETTINGS:
        settings.pop(k, None)
    lib["settings"] = settings
    icons = data.get("icons") or {}
    lib["icons"] = {k: v for k, v in icons.items() if isinstance(k, str) and isinstance(v, str)}
    hosts = data.get("hosts") or {}
    lib["hosts"] = {k: v for k, v in hosts.items() if isinstance(k, str) and isinstance(v, dict)}
    return lib


def keep_secrets(old: dict, incoming: dict) -> dict:
    """Keep stored credentials when a sync omits them."""
    old_contacts = {c.get("id"): c for c in old.get("contacts") or [] if c.get("id")}
    for contact in incoming.get("contacts") or []:
        prev = old_contacts.get(contact.get("id"))
        if not prev:
            continue
        prev_eps = prev.get("endpoints") or []
        for i, endpoint in enumerate(contact.get("endpoints") or []):
            if endpoint.get("credential"):
                continue
            if i < len(prev_eps) and prev_eps[i].get("credential"):
                endpoint["credential"] = prev_eps[i]["credential"]
    old_routes = {r.get("id"): r for r in old.get("routes") or [] if r.get("id")}
    for route in incoming.get("routes") or []:
        prev = old_routes.get(route.get("id"))
        if not prev:
            continue
        prev_hops = prev.get("hops") or []
        for i, hop in enumerate(route.get("hops") or []):
            if hop.get("credential"):
                continue
            if i < len(prev_hops) and prev_hops[i].get("credential"):
                hop["credential"] = prev_hops[i]["credential"]
    return incoming


def public_user(row: tuple) -> dict:
    uid, username, role, created = row
    return {"id": uid, "username": username, "role": role, "created": created}


class Store:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.root, 0o700)
        except OSError:
            pass
        self.lock = threading.RLock()
        self.db = sqlite3.connect(str(self.root / "vmcontacts-cloud.db"), check_same_thread=False)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=NORMAL")
        self.db.execute("PRAGMA foreign_keys=ON")
        self._migrate()
        self._bootstrap()

    def close(self) -> None:
        with self.lock:
            self.db.close()

    def _table_cols(self, name: str) -> list[str]:
        return [r[1] for r in self.db.execute(f"PRAGMA table_info({name})")]

    def _migrate(self) -> None:
        self.db.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id TEXT PRIMARY KEY,
                username TEXT NOT NULL UNIQUE,
                password TEXT NOT NULL,
                role TEXT NOT NULL,
                created REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS sessions (
                hash TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                expires REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS keys (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                name TEXT NOT NULL,
                hash TEXT NOT NULL UNIQUE,
                created REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS library (
                user_id TEXT PRIMARY KEY,
                rev INTEGER NOT NULL,
                data TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS tombstones (
                user_id TEXT NOT NULL,
                kind TEXT NOT NULL,
                oid TEXT NOT NULL,
                rev INTEGER NOT NULL,
                PRIMARY KEY (user_id, kind, oid)
            );
            CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS activity (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                kind TEXT NOT NULL,
                contact_id TEXT NOT NULL,
                at REAL NOT NULL,
                client_ip TEXT NOT NULL,
                gps TEXT NOT NULL,
                app TEXT NOT NULL,
                version TEXT NOT NULL,
                user_agent TEXT NOT NULL,
                extra TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS activity_user_at ON activity(user_id, at);
            """
        )
        self._migrate_legacy()
        self.db.commit()

    def _migrate_legacy(self) -> None:
        lib_cols = self._table_cols("library")
        key_cols = self._table_cols("keys")
        if "user_id" in lib_cols and "user_id" in key_cols:
            return
        old_lib = None
        old_rev = 0
        old_keys = []
        old_stones = []
        tables = {r[0] for r in self.db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "library" in tables and "id" in lib_cols:
            row = self.db.execute("SELECT data FROM library WHERE id=1").fetchone()
            old_lib = row[0] if row else None
            if "meta" in tables:
                rev = self.db.execute("SELECT value FROM meta WHERE key='rev'").fetchone()
                old_rev = int(rev[0]) if rev else 0
        if "keys" in tables and "user_id" not in key_cols:
            old_keys = self.db.execute("SELECT id, name, hash, created FROM keys").fetchall()
        if "tombstones" in tables and "user_id" not in self._table_cols("tombstones"):
            old_stones = self.db.execute("SELECT kind, oid, rev FROM tombstones").fetchall()
        self.db.executescript(
            """
            DROP TABLE IF EXISTS library;
            DROP TABLE IF EXISTS keys;
            DROP TABLE IF EXISTS tombstones;
            CREATE TABLE library (
                user_id TEXT PRIMARY KEY, rev INTEGER NOT NULL, data TEXT NOT NULL
            );
            CREATE TABLE keys (
                id TEXT PRIMARY KEY, user_id TEXT NOT NULL, name TEXT NOT NULL,
                hash TEXT NOT NULL UNIQUE, created REAL NOT NULL
            );
            CREATE TABLE tombstones (
                user_id TEXT NOT NULL, kind TEXT NOT NULL, oid TEXT NOT NULL, rev INTEGER NOT NULL,
                PRIMARY KEY (user_id, kind, oid)
            );
            """
        )
        uid = self._ensure_user_locked(
            os.environ.get("CLOUD_USER", "bot").strip() or "bot",
            os.environ.get("CLOUD_PASSWORD") or secrets.token_urlsafe(18),
            "admin",
        )
        if old_lib:
            self.db.execute(
                "UPDATE library SET rev=?, data=? WHERE user_id=?",
                (old_rev, old_lib, uid),
            )
        for kid, name, digest, created in old_keys:
            self.db.execute(
                "INSERT OR IGNORE INTO keys VALUES (?, ?, ?, ?, ?)",
                (kid, uid, name, digest, created),
            )
        for kind, oid, rev in old_stones:
            self.db.execute(
                "INSERT OR REPLACE INTO tombstones VALUES (?, ?, ?, ?)",
                (uid, kind, oid, rev),
            )

    def _bootstrap(self) -> None:
        username = (os.environ.get("CLOUD_USER") or "bot").strip() or "bot"
        password = os.environ.get("CLOUD_PASSWORD") or ""
        with self.lock:
            n = self.db.execute("SELECT COUNT(*) FROM users").fetchone()[0]
            if n == 0:
                if not password:
                    password = secrets.token_urlsafe(18)
                    path = self.root / "bootstrap.password"
                    path.write_text(password + "\n", encoding="utf-8")
                    os.chmod(path, 0o600)
                    print(f"generated bootstrap password in {path}", flush=True)
                self._ensure_user_locked(username, password, "admin")
            elif password:
                row = self.db.execute(
                    "SELECT id FROM users WHERE username=?", (username,)
                ).fetchone()
                if row:
                    self.db.execute(
                        "UPDATE users SET password=? WHERE id=?",
                        (hash_password(password), row[0]),
                    )
                else:
                    self._ensure_user_locked(username, password, "admin")
            env_key = os.environ.get("API_KEY", "").strip()
            if env_key:
                uid = self._user_id_locked(username) or self.db.execute(
                    "SELECT id FROM users ORDER BY created LIMIT 1"
                ).fetchone()[0]
                self._upsert_key_locked(uid, "bootstrap", env_key)
            self.db.commit()

    def _user_id_locked(self, username: str) -> Optional[str]:
        row = self.db.execute("SELECT id FROM users WHERE username=?", (username,)).fetchone()
        return row[0] if row else None

    def _ensure_user_locked(self, username: str, password: str, role: str) -> str:
        row = self.db.execute("SELECT id FROM users WHERE username=?", (username,)).fetchone()
        if row:
            return row[0]
        uid = secrets.token_hex(16)
        self.db.execute(
            "INSERT INTO users VALUES (?, ?, ?, ?, ?)",
            (uid, username, hash_password(password), role, time.time()),
        )
        self.db.execute(
            "INSERT INTO library VALUES (?, 0, ?)", (uid, json.dumps(empty_library()))
        )
        return uid

    def _ensure_library_locked(self, user_id: str) -> None:
        if self.db.execute("SELECT user_id FROM library WHERE user_id=?", (user_id,)).fetchone() is None:
            self.db.execute(
                "INSERT INTO library VALUES (?, 0, ?)", (user_id, json.dumps(empty_library()))
            )

    def _upsert_key_locked(self, user_id: str, name: str, raw: str) -> str:
        digest = hash_key(raw)
        row = self.db.execute("SELECT id FROM keys WHERE hash=?", (digest,)).fetchone()
        if row:
            return row[0]
        kid = hashlib.sha256((user_id + name + raw).encode()).hexdigest()[:16]
        self.db.execute(
            "INSERT OR REPLACE INTO keys VALUES (?, ?, ?, ?, ?)",
            (kid, user_id, name, digest, time.time()),
        )
        return kid

    def login(self, username: str, password: str) -> Optional[dict]:
        with self.lock:
            row = self.db.execute(
                "SELECT id, username, password, role, created FROM users WHERE username=?",
                (username,),
            ).fetchone()
            if not row or not check_password(password, row[2]):
                return None
            token = "vms_" + secrets.token_urlsafe(32)
            self.db.execute(
                "INSERT INTO sessions VALUES (?, ?, ?)",
                (hash_key(token), row[0], time.time() + SESSION_TTL),
            )
            self.db.execute("DELETE FROM sessions WHERE expires < ?", (time.time(),))
            self.db.commit()
            user = public_user((row[0], row[1], row[3], row[4]))
        return {"token": token, "user": user}

    def logout(self, token: str) -> None:
        if not token:
            return
        with self.lock:
            self.db.execute("DELETE FROM sessions WHERE hash=?", (hash_key(token),))
            self.db.commit()

    def resolve(self, token: str = "", basic: str = "") -> Optional[dict]:
        if basic:
            try:
                raw = base64.b64decode(basic).decode("utf-8")
                username, password = raw.split(":", 1)
            except (ValueError, UnicodeDecodeError):
                return None
            with self.lock:
                row = self.db.execute(
                    "SELECT id, username, role, created, password FROM users WHERE username=?",
                    (username,),
                ).fetchone()
            if not row or not check_password(password, row[4]):
                return None
            return {**public_user(row[:4]), "auth": "password"}
        if not token:
            return None
        digest = hash_key(token)
        with self.lock:
            if token.startswith("vms_"):
                row = self.db.execute(
                    "SELECT user_id, expires FROM sessions WHERE hash=?", (digest,)
                ).fetchone()
                if not row or row[1] < time.time():
                    if row:
                        self.db.execute("DELETE FROM sessions WHERE hash=?", (digest,))
                        self.db.commit()
                    return None
                user = self.db.execute(
                    "SELECT id, username, role, created FROM users WHERE id=?", (row[0],)
                ).fetchone()
                return {**public_user(user), "auth": "session"} if user else None
            row = self.db.execute(
                "SELECT user_id FROM keys WHERE hash=?", (digest,)
            ).fetchone()
            if not row:
                return None
            user = self.db.execute(
                "SELECT id, username, role, created FROM users WHERE id=?", (row[0],)
            ).fetchone()
            return {**public_user(user), "auth": "key"} if user else None

    def rev(self, user_id: str) -> int:
        with self.lock:
            self._ensure_library_locked(user_id)
            return int(self.db.execute("SELECT rev FROM library WHERE user_id=?", (user_id,)).fetchone()[0])

    def library(self, user_id: str) -> dict:
        with self.lock:
            self._ensure_library_locked(user_id)
            raw = self.db.execute("SELECT data FROM library WHERE user_id=?", (user_id,)).fetchone()[0]
            return json.loads(raw)

    def tombstones(self, user_id: str, since: int = 0) -> list:
        with self.lock:
            rows = self.db.execute(
                "SELECT kind, oid, rev FROM tombstones WHERE user_id=? AND rev > ? ORDER BY rev",
                (user_id, since),
            ).fetchall()
        return [{"kind": k, "id": i, "rev": r} for k, i, r in rows]

    def snapshot(self, user_id: str, since: int = 0) -> dict:
        return {
            "rev": self.rev(user_id),
            "library": self.library(user_id),
            "tombstones": self.tombstones(user_id, since),
        }

    def put_library(self, user_id: str, data: dict) -> dict:
        incoming = strip_library(data)
        with self.lock:
            self._ensure_library_locked(user_id)
            old = json.loads(
                self.db.execute("SELECT data FROM library WHERE user_id=?", (user_id,)).fetchone()[0]
            )
            incoming = keep_secrets(old, incoming)
            rev = int(self.db.execute("SELECT rev FROM library WHERE user_id=?", (user_id,)).fetchone()[0]) + 1
            for kind in KINDS:
                old_ids = {r.get("id") for r in old.get(kind) or [] if r.get("id")}
                new_ids = {r.get("id") for r in incoming.get(kind) or [] if r.get("id")}
                for oid in old_ids - new_ids:
                    self.db.execute(
                        "INSERT OR REPLACE INTO tombstones VALUES (?, ?, ?, ?)",
                        (user_id, kind, oid, rev),
                    )
                for oid in new_ids:
                    self.db.execute(
                        "DELETE FROM tombstones WHERE user_id=? AND kind=? AND oid=?",
                        (user_id, kind, oid),
                    )
            self.db.execute(
                "UPDATE library SET data=?, rev=? WHERE user_id=?",
                (json.dumps(incoming), rev, user_id),
            )
            self.db.commit()
        return self.snapshot(user_id)

    def list_keys(self, user_id: str) -> list:
        with self.lock:
            rows = self.db.execute(
                "SELECT id, name, created FROM keys WHERE user_id=? ORDER BY created",
                (user_id,),
            ).fetchall()
        return [{"id": i, "name": n, "created": c} for i, n, c in rows]

    def create_key(self, user_id: str, name: str) -> dict:
        raw = "vmc_" + secrets.token_urlsafe(32)
        with self.lock:
            kid = hashlib.sha256((user_id + name + raw).encode()).hexdigest()[:16]
            self.db.execute(
                "INSERT INTO keys VALUES (?, ?, ?, ?, ?)",
                (kid, user_id, name or "key", hash_key(raw), time.time()),
            )
            self.db.commit()
        return {"id": kid, "name": name or "key", "key": raw}

    def delete_key(self, user_id: str, kid: str) -> bool:
        with self.lock:
            cur = self.db.execute("DELETE FROM keys WHERE id=? AND user_id=?", (kid, user_id))
            self.db.commit()
            return cur.rowcount > 0

    def list_users(self) -> list:
        with self.lock:
            rows = self.db.execute(
                "SELECT id, username, role, created FROM users ORDER BY created"
            ).fetchall()
        return [public_user(r) for r in rows]

    def create_user(self, username: str, password: str, role: str = "user") -> dict:
        username = username.strip()
        if not username or not password:
            raise ValueError("Username and password are required.")
        if role not in ("admin", "user"):
            raise ValueError("Role must be admin or user.")
        with self.lock:
            if self._user_id_locked(username):
                raise ValueError("That username is already taken.")
            uid = self._ensure_user_locked(username, password, role)
            self.db.commit()
            row = self.db.execute(
                "SELECT id, username, role, created FROM users WHERE id=?", (uid,)
            ).fetchone()
        return public_user(row)

    def set_password(self, user_id: str, password: str) -> bool:
        if not password:
            return False
        with self.lock:
            cur = self.db.execute(
                "UPDATE users SET password=? WHERE id=?", (hash_password(password), user_id)
            )
            self.db.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))
            self.db.commit()
            return cur.rowcount > 0

    def delete_user(self, actor_id: str, user_id: str) -> bool:
        if actor_id == user_id:
            return False
        with self.lock:
            n = self.db.execute("SELECT COUNT(*) FROM users WHERE role='admin'").fetchone()[0]
            row = self.db.execute("SELECT role FROM users WHERE id=?", (user_id,)).fetchone()
            if not row:
                return False
            if row[0] == "admin" and n <= 1:
                return False
            self.db.execute("DELETE FROM keys WHERE user_id=?", (user_id,))
            self.db.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))
            self.db.execute("DELETE FROM library WHERE user_id=?", (user_id,))
            self.db.execute("DELETE FROM tombstones WHERE user_id=?", (user_id,))
            self.db.execute("DELETE FROM activity WHERE user_id=?", (user_id,))
            cur = self.db.execute("DELETE FROM users WHERE id=?", (user_id,))
            self.db.commit()
        if cur.rowcount:
            ensure_remote().drop_user(user_id)
        return cur.rowcount > 0

    def upsert_contact(self, user_id: str, contact: dict) -> dict:
        lib = self.library(user_id)
        cid = contact.get("id") or secrets.token_hex(16)
        contact = dict(contact)
        contact["id"] = cid
        rows = [c for c in lib["contacts"] if c.get("id") != cid]
        rows.append(contact)
        lib["contacts"] = rows
        self.put_library(user_id, lib)
        for row in self.library(user_id).get("contacts") or []:
            if row.get("id") == cid:
                return row
        return contact

    def delete_kind(self, user_id: str, kind: str, oid: str) -> bool:
        lib = self.library(user_id)
        before = len(lib.get(kind) or [])
        lib[kind] = [r for r in lib.get(kind) or [] if r.get("id") != oid]
        if len(lib[kind]) == before:
            return False
        if kind == "groups":
            for g in lib["groups"]:
                if g.get("parent") == oid:
                    g["parent"] = ""
            for c in lib["contacts"]:
                if c.get("group") == oid:
                    c["group"] = ""
        if kind == "contacts":
            lib["forwards"] = [f for f in lib["forwards"] if f.get("contact") != oid]
        self.put_library(user_id, lib)
        return True

    def record(self, user_id: str, kind: str, meta: dict, contact_id: str = "", extra: Optional[dict] = None) -> None:
        with self.lock:
            self.db.execute(
                "INSERT INTO activity VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    secrets.token_hex(12),
                    user_id,
                    kind,
                    contact_id or "",
                    time.time(),
                    str(meta.get("client_ip") or ""),
                    str(meta.get("gps") or ""),
                    str(meta.get("app") or ""),
                    str(meta.get("version") or ""),
                    str(meta.get("user_agent") or "")[:300],
                    json.dumps(extra or {}, ensure_ascii=False),
                ),
            )
            self.db.execute(
                "DELETE FROM activity WHERE user_id=? AND id NOT IN ("
                "SELECT id FROM activity WHERE user_id=? ORDER BY at DESC LIMIT 2000)",
                (user_id, user_id),
            )
            self.db.commit()

    def history(self, user_id: str, contact_id: str = "", limit: int = 200) -> list:
        with self.lock:
            if contact_id:
                rows = self.db.execute(
                    "SELECT id, kind, contact_id, at, client_ip, gps, app, version, user_agent, extra "
                    "FROM activity WHERE user_id=? AND (contact_id=? OR contact_id='') "
                    "ORDER BY at DESC LIMIT ?",
                    (user_id, contact_id, limit),
                ).fetchall()
            else:
                rows = self.db.execute(
                    "SELECT id, kind, contact_id, at, client_ip, gps, app, version, user_agent, extra "
                    "FROM activity WHERE user_id=? ORDER BY at DESC LIMIT ?",
                    (user_id, limit),
                ).fetchall()
        out = []
        for row in rows:
            extra = {}
            try:
                extra = json.loads(row[9] or "{}")
            except ValueError:
                extra = {}
            out.append({
                "id": row[0],
                "kind": row[1],
                "contact_id": row[2],
                "at": row[3],
                "client_ip": row[4],
                "gps": row[5],
                "app": row[6],
                "version": row[7],
                "user_agent": row[8],
                "extra": extra,
            })
        return out


STORE: Optional[Store] = None


def store() -> Store:
    assert STORE is not None
    return STORE


def ensure_remote() -> remote_mod.Remote:
    if remote_mod.REMOTE is None:
        remote_mod.REMOTE = remote_mod.Remote(data_dir())
    return remote_mod.REMOTE


MIME = {
    ".html": "text/html; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".svg": "image/svg+xml",
    ".json": "application/json",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".ico": "image/x-icon",
    ".woff": "font/woff",
    ".woff2": "font/woff2",
    ".map": "application/json",
}


class Handler(BaseHTTPRequestHandler):
    server_version = "vmcontacts-cloud/2"
    user: Optional[dict] = None

    def log_message(self, fmt: str, *args: Any) -> None:
        print("%s - %s" % (self.address_string(), fmt % args), flush=True)

    def _cors(self) -> None:
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header(
            "Access-Control-Allow-Headers",
            "Authorization, Content-Type, X-Api-Key, X-VMC-App, X-VMC-Version, X-VMC-GPS",
        )
        self.send_header("Access-Control-Allow-Methods", "GET, PUT, POST, PATCH, DELETE, OPTIONS")

    def _json(self, code: int, payload: Any) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self._cors()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self) -> Any:
        n = int(self.headers.get("Content-Length") or 0)
        if n > MAX_BODY:
            raise ValueError("request too large")
        raw = self.rfile.read(n) if n else b"{}"
        if not raw:
            return {}
        return json.loads(raw.decode("utf-8"))

    def _token(self) -> str:
        auth = self.headers.get("Authorization") or ""
        if auth.lower().startswith("bearer "):
            return auth[7:].strip()
        query = parse_qs(urlparse(self.path).query)
        if query.get("token"):
            return query["token"][0]
        return (self.headers.get("X-Api-Key") or "").strip()

    def _client_meta(self) -> dict:
        forwarded = (self.headers.get("X-Forwarded-For") or "").split(",")[0].strip()
        real = (self.headers.get("X-Real-IP") or "").strip()
        return {
            "client_ip": forwarded or real or self.client_address[0],
            "gps": (self.headers.get("X-VMC-GPS") or "").strip(),
            "app": (self.headers.get("X-VMC-App") or "").strip() or "unknown",
            "version": (self.headers.get("X-VMC-Version") or "").strip(),
            "user_agent": self.headers.get("User-Agent") or "",
        }

    def _bytes(self, code: int, data: bytes, content_type: str, filename: str = "") -> None:
        self.send_response(code)
        self._cors()
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        if filename:
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.end_headers()
        self.wfile.write(data)

    def _basic(self) -> str:
        auth = self.headers.get("Authorization") or ""
        if auth.lower().startswith("basic "):
            return auth[6:].strip()
        return ""

    def _require_user(self) -> bool:
        user = store().resolve(self._token(), self._basic())
        if user:
            self.user = user
            return True
        self._json(401, {"error": "Login or API key required."})
        return False

    def _require_session(self) -> bool:
        if not self._require_user():
            return False
        if self.user and self.user.get("auth") in ("session", "password"):
            return True
        self._json(403, {"error": "Log in with username and password to manage keys."})
        return False

    def _require_admin(self) -> bool:
        if not self._require_session():
            return False
        if self.user and self.user.get("role") == "admin":
            return True
        self._json(403, {"error": "Admin access required."})
        return False

    def do_OPTIONS(self) -> None:  # noqa: N802
        self.send_response(204)
        self._cors()
        self.end_headers()

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        if path == "/health":
            self._json(200, {"ok": True})
            return
        if (self.headers.get("Upgrade") or "").lower() == "websocket" and path.startswith("/api/"):
            self._websocket(path, parse_qs(parsed.query))
            return
        if path.startswith("/api/"):
            self._api_get(path, parse_qs(parsed.query))
            return
        self._static(parsed.path)

    def do_PUT(self) -> None:  # noqa: N802
        self._api_write("PUT")

    def do_POST(self) -> None:  # noqa: N802
        self._api_write("POST")

    def do_PATCH(self) -> None:  # noqa: N802
        self._api_write("PATCH")

    def do_DELETE(self) -> None:  # noqa: N802
        self._api_write("DELETE")

    def _api_get(self, path: str, query: dict) -> None:
        if path == "/api/v1/me":
            if not self._require_user():
                return
            self._json(200, {"user": {k: self.user[k] for k in ("id", "username", "role", "created")}})
            return
        if path == "/api/v1/library":
            if not self._require_user():
                return
            since = int((query.get("since") or ["0"])[0] or 0)
            store().record(self.user["id"], "query", self._client_meta(), extra={"path": "library"})
            self._json(200, store().snapshot(self.user["id"], since))
            return
        if path == "/api/v1/history":
            if not self._require_user():
                return
            cid = (query.get("contact") or [""])[0]
            self._json(200, {"history": store().history(self.user["id"], cid)})
            return
        if path == "/api/v1/ssh-keys":
            if not self._require_user():
                return
            self._json(200, {"keys": ensure_remote().list_ssh_keys(self.user["id"])})
            return
        if path.startswith("/api/v1/ssh-keys/"):
            if not self._require_user():
                return
            parts = path.split("/")
            name = parts[4] if len(parts) > 4 else ""
            private = len(parts) > 5 and parts[5] == "private"
            try:
                blob = ensure_remote().read_ssh_key(self.user["id"], name, private=private)
            except FileNotFoundError:
                self._json(404, {"error": "No such SSH key."})
                return
            filename = f"{name}{'' if private else '.pub'}"
            self._bytes(200, blob.encode("utf-8"), "application/octet-stream", filename)
            return
        if path.startswith("/api/v1/sessions/") and path.endswith("/files"):
            if not self._require_user():
                return
            sid = path.split("/")[4]
            sess = ensure_remote().get_session(self.user["id"], sid)
            if sess is None:
                self._json(404, {"error": "No such session."})
                return
            loc = (query.get("path") or ["."])[0]
            try:
                if (query.get("download") or [""])[0]:
                    data = ensure_remote().read_file(sess, loc)
                    self._bytes(200, data, "application/octet-stream", Path(loc).name or "file")
                    return
                self._json(200, ensure_remote().list_files(sess, loc))
            except Exception as e:
                self._json(400, {"error": str(e)})
            return
        if path == "/api/v1/contacts":
            if not self._require_user():
                return
            store().record(self.user["id"], "query", self._client_meta(), extra={"path": "contacts"})
            self._json(200, {"contacts": store().library(self.user["id"]).get("contacts") or []})
            return
        if path.startswith("/api/v1/contacts/"):
            if not self._require_user():
                return
            cid = path.rsplit("/", 1)[-1]
            for c in store().library(self.user["id"]).get("contacts") or []:
                if c.get("id") == cid:
                    store().record(self.user["id"], "query", self._client_meta(), contact_id=cid)
                    self._json(200, c)
                    return
            self._json(404, {"error": "No such contact."})
            return
        if path == "/api/v1/keys":
            if not self._require_session():
                return
            self._json(200, {"keys": store().list_keys(self.user["id"])})
            return
        if path == "/api/v1/users":
            if not self._require_admin():
                return
            self._json(200, {"users": store().list_users()})
            return
        if path.startswith("/api/v1/users/") and path.endswith("/keys"):
            if not self._require_admin():
                return
            uid = path.split("/")[4]
            self._json(200, {"keys": store().list_keys(uid)})
            return
        self._json(404, {"error": "Not found."})

    def _api_write(self, method: str) -> None:
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        if not path.startswith("/api/"):
            self._json(404, {"error": "Not found."})
            return
        try:
            body = self._read_json() if method in ("PUT", "POST", "PATCH") else {}
        except (ValueError, json.JSONDecodeError) as e:
            self._json(400, {"error": f"Invalid JSON: {e}"})
            return
        if method == "POST" and path == "/api/v1/login":
            username = str((body or {}).get("username") or "")
            password = str((body or {}).get("password") or "")
            got = store().login(username, password)
            if not got:
                self._json(401, {"error": "Invalid username or password."})
                return
            self._json(200, got)
            return
        if method == "POST" and path == "/api/v1/logout":
            store().logout(self._token())
            self._json(200, {"ok": True})
            return
        if method == "PUT" and path == "/api/v1/library":
            if not self._require_user():
                return
            lib = body.get("library") if isinstance(body, dict) and "library" in body else body
            snap = store().put_library(self.user["id"], lib if isinstance(lib, dict) else {})
            store().record(self.user["id"], "import", self._client_meta(), extra={"rev": snap.get("rev")})
            self._json(200, snap)
            return
        if method == "POST" and path == "/api/v1/sync":
            if not self._require_user():
                return
            self._sync(body if isinstance(body, dict) else {})
            return
        if method == "POST" and path == "/api/v1/ssh-keys":
            if not self._require_user():
                return
            try:
                key = ensure_remote().put_ssh_key(
                    self.user["id"],
                    str((body or {}).get("name") or ""),
                    str((body or {}).get("public") or ""),
                    str((body or {}).get("private") or ""),
                )
            except ValueError as e:
                self._json(400, {"error": str(e)})
                return
            self._json(200, key)
            return
        if method == "POST" and path == "/api/v1/sessions":
            if not self._require_user():
                return
            cid = str((body or {}).get("contact") or "")
            kind = str((body or {}).get("kind") or "ssh")
            contact = next((c for c in store().library(self.user["id"]).get("contacts") or [] if c.get("id") == cid), None)
            if contact is None:
                self._json(404, {"error": "No such contact."})
                return
            try:
                sess = ensure_remote().open_session(self.user["id"], contact, kind)
            except Exception as e:
                self._json(400, {"error": str(e)})
                return
            store().record(self.user["id"], "export", self._client_meta(), contact_id=cid, extra={"session": kind})
            self._json(200, {"id": sess.id, "kind": sess.kind, "contact": cid})
            return
        if method == "POST" and path.startswith("/api/v1/sessions/") and path.endswith("/files"):
            if not self._require_user():
                return
            sid = path.split("/")[4]
            sess = ensure_remote().get_session(self.user["id"], sid)
            if sess is None:
                self._json(404, {"error": "No such session."})
                return
            loc = str((body or {}).get("path") or "")
            raw = (body or {}).get("content") or ""
            try:
                data = base64.b64decode(raw) if (body or {}).get("encoding") == "base64" else str(raw).encode()
                ensure_remote().write_file(sess, loc, data)
            except Exception as e:
                self._json(400, {"error": str(e)})
                return
            self._json(200, {"ok": True})
            return
        if method == "POST" and path == "/api/v1/keys":
            if not self._require_session():
                return
            name = str((body or {}).get("name") or "key")
            self._json(200, store().create_key(self.user["id"], name))
            return
        if method == "DELETE" and path.startswith("/api/v1/keys/"):
            if not self._require_session():
                return
            kid = path.rsplit("/", 1)[-1]
            if store().delete_key(self.user["id"], kid):
                self._json(200, {"ok": True})
            else:
                self._json(404, {"error": "No such API key."})
            return
        if method == "POST" and path == "/api/v1/users":
            if not self._require_admin():
                return
            try:
                user = store().create_user(
                    str((body or {}).get("username") or ""),
                    str((body or {}).get("password") or ""),
                    str((body or {}).get("role") or "user"),
                )
            except ValueError as e:
                self._json(400, {"error": str(e)})
                return
            self._json(200, user)
            return
        if method == "PATCH" and path.startswith("/api/v1/users/"):
            if not self._require_admin():
                return
            uid = path.rsplit("/", 1)[-1]
            password = str((body or {}).get("password") or "")
            if store().set_password(uid, password):
                self._json(200, {"ok": True})
            else:
                self._json(400, {"error": "Cannot update that user."})
            return
        if method == "DELETE" and path.startswith("/api/v1/users/") and path.count("/") == 4:
            if not self._require_admin():
                return
            uid = path.rsplit("/", 1)[-1]
            if store().delete_user(self.user["id"], uid):
                self._json(200, {"ok": True})
            else:
                self._json(400, {"error": "Cannot delete that user."})
            return
        if method == "POST" and path.startswith("/api/v1/users/") and path.endswith("/keys"):
            if not self._require_admin():
                return
            uid = path.split("/")[4]
            name = str((body or {}).get("name") or "key")
            self._json(200, store().create_key(uid, name))
            return
        if method == "PUT" and path.startswith("/api/v1/contacts/"):
            if not self._require_user():
                return
            contact = body if isinstance(body, dict) else {}
            contact["id"] = path.rsplit("/", 1)[-1]
            saved = store().upsert_contact(self.user["id"], contact)
            store().record(self.user["id"], "import", self._client_meta(), contact_id=saved.get("id") or "")
            self._json(200, saved)
            return
        if method == "POST" and path == "/api/v1/contacts":
            if not self._require_user():
                return
            saved = store().upsert_contact(self.user["id"], body if isinstance(body, dict) else {})
            store().record(self.user["id"], "import", self._client_meta(), contact_id=saved.get("id") or "")
            self._json(200, saved)
            return
        if method == "DELETE" and path.startswith("/api/v1/ssh-keys/"):
            if not self._require_user():
                return
            name = path.rsplit("/", 1)[-1]
            if ensure_remote().delete_ssh_key(self.user["id"], name):
                self._json(200, {"ok": True})
            else:
                self._json(404, {"error": "No such SSH key."})
            return
        if method == "DELETE" and path.startswith("/api/v1/sessions/"):
            if not self._require_user():
                return
            sid = path.rsplit("/", 1)[-1]
            if ensure_remote().close_session(self.user["id"], sid):
                self._json(200, {"ok": True})
            else:
                self._json(404, {"error": "No such session."})
            return
        if method == "DELETE" and path.startswith("/api/v1/"):
            if not self._require_user():
                return
            parts = path.split("/")
            if len(parts) == 5 and parts[3] in KINDS:
                if store().delete_kind(self.user["id"], parts[3], parts[4]):
                    self._json(200, {"ok": True, "rev": store().rev(self.user["id"])})
                else:
                    self._json(404, {"error": "Not found."})
                return
        self._json(404, {"error": "Not found."})

    def _sync(self, body: dict) -> None:
        since = int(body.get("rev") or 0)
        incoming = body.get("library")
        if incoming is not None:
            store().put_library(self.user["id"], incoming if isinstance(incoming, dict) else {})
            store().record(self.user["id"], "import", self._client_meta(), extra={"path": "sync"})
        else:
            store().record(self.user["id"], "query", self._client_meta(), extra={"path": "sync"})
        snap = store().snapshot(self.user["id"], since)
        store().record(self.user["id"], "export", self._client_meta(), extra={"path": "sync", "rev": snap.get("rev")})
        self._json(200, snap)

    def _websocket(self, path: str, query: dict) -> None:
        if not self._require_user():
            return
        parts = path.split("/")
        if len(parts) != 6 or parts[3] != "sessions" or parts[5] != "ws":
            self._json(404, {"error": "Not found."})
            return
        sess = ensure_remote().get_session(self.user["id"], parts[4])
        if sess is None:
            self._json(404, {"error": "No such session."})
            return
        ws = accept_websocket(self)
        if ws is None:
            self._json(400, {"error": "WebSocket handshake failed."})
            return
        if sess.kind == "ssh":
            ensure_remote().pump_ssh(sess, ws)
        else:
            ensure_remote().pump_tcp(sess, ws)

    def _static(self, path: str) -> None:
        root = web_dir()
        if root is None:
            self._json(404, {"error": "Not found."})
            return
        rel = path.lstrip("/") or "index.html"
        dest = (root / rel).resolve()
        root_res = root.resolve()
        if root_res not in dest.parents and dest != root_res:
            self.send_error(403)
            return
        if dest.is_dir():
            dest = dest / "index.html"
        if not dest.is_file():
            dest = root / "index.html"
        data = dest.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", MIME.get(dest.suffix, "application/octet-stream"))
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def serve(host: str = "", port: int = 0) -> ThreadingHTTPServer:
    global STORE
    STORE = Store(data_dir())
    remote_mod.REMOTE = remote_mod.Remote(data_dir())
    host = host or os.environ.get("HOST", "0.0.0.0")
    port = port or int(os.environ.get("PORT", "3798"))
    httpd = ThreadingHTTPServer((host, port), Handler)
    return httpd


def main() -> None:
    httpd = serve()
    host, port = httpd.server_address[:2]
    print(f"vmcontacts cloud listening on {host}:{port}", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
        if STORE:
            STORE.close()


if __name__ == "__main__":
    main()
