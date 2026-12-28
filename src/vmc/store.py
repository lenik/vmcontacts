# Copyright (C) 2026 Lenik <vmcontacts@bodz.net>
# SPDX-License-Identifier: AGPL-3.0-or-later

from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import sqlite3
import threading
from pathlib import Path
from typing import Optional

from .i18n import _
from .model import (
    DEFAULT_SETTINGS,
    ConnectionLog,
    Contact,
    Endpoint,
    Group,
    PortForward,
    ProviderAccount,
    Route,
    StateSample,
    VmcError,
)

MIGRATIONS = [
    """
    CREATE TABLE contacts (id TEXT PRIMARY KEY, provider TEXT, external_id TEXT, data TEXT NOT NULL);
    CREATE INDEX contacts_ext ON contacts(provider, external_id);
    CREATE TABLE groups (id TEXT PRIMARY KEY, data TEXT NOT NULL);
    CREATE TABLE routes (id TEXT PRIMARY KEY, data TEXT NOT NULL);
    CREATE TABLE accounts (id TEXT PRIMARY KEY, data TEXT NOT NULL);
    CREATE TABLE forwards (id TEXT PRIMARY KEY, data TEXT NOT NULL);
    CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
    CREATE TABLE connlog (
        id INTEGER PRIMARY KEY AUTOINCREMENT, contact TEXT, name TEXT, endpoint TEXT,
        route TEXT, started REAL, ended REAL, status INTEGER, detail TEXT DEFAULT '');
    CREATE INDEX connlog_contact ON connlog(contact, started);
    CREATE TABLE samples (contact TEXT, time REAL, state TEXT, latency REAL);
    CREATE INDEX samples_contact ON samples(contact, time);
    """,
]

_KINDS = {
    "groups": Group,
    "routes": Route,
    "accounts": ProviderAccount,
    "forwards": PortForward,
}

ICON_EXTS = {".png", ".jpg", ".jpeg", ".svg", ".gif", ".bmp", ".ico", ".webp"}


def data_dir() -> Path:
    env = os.environ.get("VMCONTACTS_HOME")
    if env:
        return Path(env)
    from .plat import data_home

    return data_home() / "vmcontacts"


def search_text(c: Contact) -> str:
    parts = [c.name, c.description, c.os, " ".join(c.tags), c.public_ip]
    parts += [str(v) for v in (c.geo or {}).values()]
    for e in c.endpoints:
        parts += [e.host, e.user, e.protocol, e.label]
    for k, v in c.metadata.items():
        parts += [str(k), str(v)]
    return " ".join(p for p in parts if p)


class Store:
    def __init__(self, root: Optional[Path] = None) -> None:
        self.root = Path(root) if root else data_dir()
        self.root.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.root, 0o700)
        except OSError:
            pass
        self.icon_dir = self.root / "icons"
        self.icon_dir.mkdir(exist_ok=True)
        self.lock = threading.RLock()
        self.db = sqlite3.connect(str(self.root / "vmcontacts.db"), check_same_thread=False)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=NORMAL")
        self._migrate()
        self.fts = self._init_fts()
        self.contacts: dict = {}
        for kind in _KINDS:
            setattr(self, kind, {})
        self._load()

    def close(self) -> None:
        with self.lock:
            self.db.close()

    def _migrate(self) -> None:
        ver = self.db.execute("PRAGMA user_version").fetchone()[0]
        for i, sql in enumerate(MIGRATIONS[ver:], start=ver + 1):
            self.db.executescript(sql)
            self.db.execute(f"PRAGMA user_version={i}")
        self.db.commit()

    def _init_fts(self) -> bool:
        try:
            self.db.execute(
                "CREATE VIRTUAL TABLE IF NOT EXISTS contact_fts USING fts5(id UNINDEXED, body)"
            )
            self.db.commit()
            return True
        except sqlite3.OperationalError:
            return False

    def _load(self) -> None:
        for (data,) in self.db.execute("SELECT data FROM contacts"):
            c = Contact.from_dict(json.loads(data))
            self.contacts[c.id] = c
        for kind, cls in _KINDS.items():
            table = getattr(self, kind)
            for (data,) in self.db.execute(f"SELECT data FROM {kind}"):
                obj = cls.from_dict(json.loads(data))
                table[obj.id] = obj
        self._fts_rows: dict = {}
        if self.fts:
            self._fts_rows = {i: r for r, i in self.db.execute("SELECT rowid, id FROM contact_fts")}
            if set(self._fts_rows) != set(self.contacts):
                self.db.execute("DELETE FROM contact_fts")
                self._fts_rows = {}
                for c in self.contacts.values():
                    self._index(c)
                self.db.commit()

    def _unindex(self, cid: str) -> None:
        row = self._fts_rows.pop(cid, None)
        if row is not None:
            self.db.execute("DELETE FROM contact_fts WHERE rowid=?", (row,))

    def _index(self, c: Contact) -> None:
        self._unindex(c.id)
        cur = self.db.execute("INSERT INTO contact_fts VALUES (?, ?)", (c.id, search_text(c)))
        self._fts_rows[c.id] = cur.lastrowid

    # contacts
    def save_contact(self, c: Contact, commit: bool = True) -> Contact:
        with self.lock:
            self.db.execute(
                "INSERT OR REPLACE INTO contacts VALUES (?, ?, ?, ?)",
                (c.id, c.provider, c.external_id, json.dumps(c.to_dict())),
            )
            if self.fts:
                self._index(c)
            self.contacts[c.id] = c
            if commit:
                self.db.commit()
        return c

    def save_contacts(self, contacts) -> None:
        with self.lock:
            for c in contacts:
                self.save_contact(c, commit=False)
            self.db.commit()

    def save_states(self, contacts) -> None:
        with self.lock:
            self.db.executemany(
                "UPDATE contacts SET data=? WHERE id=?",
                [(json.dumps(self.contacts[c.id].to_dict()), c.id) for c in contacts if c.id in self.contacts],
            )
            self.db.commit()

    def delete_contact(self, cid: str) -> None:
        with self.lock:
            self.db.execute("DELETE FROM contacts WHERE id=?", (cid,))
            if self.fts:
                self._unindex(cid)
            self.db.execute("DELETE FROM samples WHERE contact=?", (cid,))
            for f in [f for f in self.forwards.values() if f.contact == cid]:
                self.db.execute("DELETE FROM forwards WHERE id=?", (f.id,))
                del self.forwards[f.id]
            self.db.commit()
            self.contacts.pop(cid, None)

    def find_external(self, account: str, external_id: str) -> Optional[Contact]:
        for c in self.contacts.values():
            if c.provider == account and c.external_id == external_id:
                return c
        return None

    def find_contact(self, key: str) -> Contact:
        if key in self.contacts:
            return self.contacts[key]
        low = key.lower()
        hits = [c for c in self.contacts.values() if c.name.lower() == low]
        if not hits:
            hits = [c for c in self.contacts.values() if c.id.startswith(key)]
        if not hits:
            raise VmcError(_("No contact named {name}.").format(name=key))
        if len(hits) > 1:
            raise VmcError(_("Several contacts match {name}; use the id.").format(name=key))
        return hits[0]

    def text_search(self, words: list) -> set:
        if not words:
            return set(self.contacts)
        if self.fts and all(re.fullmatch(r"\w+", w) for w in words):
            q = " AND ".join(f'"{w}"*' for w in words)
            with self.lock:
                rows = self.db.execute(
                    "SELECT id FROM contact_fts WHERE contact_fts MATCH ?", (q,)
                ).fetchall()
            return {r[0] for r in rows}
        low = [w.lower() for w in words]
        return {
            c.id
            for c in self.contacts.values()
            if all(w in search_text(c).lower() for w in low)
        }

    # generic entities
    def save(self, kind: str, obj):
        with self.lock:
            self.db.execute(
                f"INSERT OR REPLACE INTO {kind} VALUES (?, ?)", (obj.id, json.dumps(obj.to_dict()))
            )
            self.db.commit()
            getattr(self, kind)[obj.id] = obj
        return obj

    def delete(self, kind: str, oid: str) -> None:
        with self.lock:
            self.db.execute(f"DELETE FROM {kind} WHERE id=?", (oid,))
            self.db.commit()
            getattr(self, kind).pop(oid, None)

    def save_group(self, g: Group) -> Group:
        if g.parent and (g.parent == g.id or g.parent in self.descendants(g.id)):
            raise VmcError(_("A group cannot be moved inside itself."))
        return self.save("groups", g)

    def delete_group(self, gid: str) -> None:
        g = self.groups.get(gid)
        if not g:
            return
        for child in list(self.groups.values()):
            if child.parent == gid:
                child.parent = g.parent
                self.save("groups", child)
        moved = [c for c in self.contacts.values() if c.group == gid]
        for c in moved:
            c.group = g.parent
        self.save_contacts(moved)
        for a in self.accounts.values():
            if a.group == gid:
                a.group = g.parent
                self.save("accounts", a)
        self.delete("groups", gid)

    def children(self, gid: str = "") -> list:
        return sorted(
            (g for g in self.groups.values() if g.parent == gid), key=lambda g: (g.order, g.name.lower())
        )

    def descendants(self, gid: str) -> set:
        out: set = set()
        stack = [gid]
        while stack:
            cur = stack.pop()
            for g in self.groups.values():
                if g.parent == cur and g.id not in out:
                    out.add(g.id)
                    stack.append(g.id)
        return out

    def group_path(self, gid: str) -> str:
        names = []
        seen = set()
        while gid and gid in self.groups and gid not in seen:
            seen.add(gid)
            g = self.groups[gid]
            names.append(g.name)
            gid = g.parent
        return "/".join(reversed(names))

    def ensure_group(self, path: str) -> str:
        parent = ""
        for name in [p for p in path.split("/") if p]:
            hit = next(
                (g for g in self.groups.values() if g.parent == parent and g.name == name and not g.query),
                None,
            )
            if hit is None:
                hit = self.save_group(Group(name=name, parent=parent))
            parent = hit.id
        return parent

    def inherited(self, gid: str, key: str):
        seen = set()
        while gid and gid in self.groups and gid not in seen:
            seen.add(gid)
            g = self.groups[gid]
            val = g.defaults.get(key)
            if val not in (None, ""):
                return val
            gid = g.parent
        return None

    def ancestry(self, gid: str) -> list:
        """Groups from the top level down to gid."""
        out, seen = [], set()
        while gid and gid in self.groups and gid not in seen:
            seen.add(gid)
            g = self.groups[gid]
            out.append(g)
            gid = g.parent
        return out[::-1]

    def inherited_tags(self, gid: str) -> list:
        out: list = []
        for g in self.ancestry(gid):
            out += [t for t in g.tags if t not in out]
        return out

    def inherited_metadata(self, gid: str) -> dict:
        out: dict = {}
        for g in self.ancestry(gid):
            out.update(g.metadata)
        return out

    def resolve(self, c: Contact, e: Endpoint) -> Endpoint:
        """Return a copy of the endpoint with group defaults applied."""
        r = copy.deepcopy(e)
        for key in ("user", "credential", "route"):
            if not getattr(r, key):
                setattr(r, key, self.inherited(c.group, key) or "")
        if r.route == "direct":
            r.route = ""
        if r.protocol == "ssh" and not r.options.get("identity"):
            ident = self.inherited(c.group, "identity")
            if ident:
                r.options["identity"] = ident
        return r

    def monitored(self, c: Contact) -> bool:
        if c.template:
            return False
        if c.monitor is not None:
            return c.monitor
        val = self.inherited(c.group, "monitor")
        return True if val is None else bool(val)

    def delete_route(self, rid: str) -> None:
        changed = []
        for c in self.contacts.values():
            hit = False
            for e in c.endpoints:
                if e.route == rid:
                    e.route = ""
                    hit = True
            if hit:
                changed.append(c)
        self.save_contacts(changed)
        for g in self.groups.values():
            if g.defaults.get("route") == rid:
                del g.defaults["route"]
                self.save("groups", g)
        self.delete("routes", rid)

    def delete_account(self, aid: str) -> None:
        changed = [c for c in self.contacts.values() if c.provider == aid]
        for c in changed:
            c.provider = ""
            c.external_id = ""
            c.synced = {}
            c.stale = False
        self.save_contacts(changed)
        self.delete("accounts", aid)

    # settings
    def settings(self) -> dict:
        out = copy.deepcopy(DEFAULT_SETTINGS)
        with self.lock:
            for k, v in self.db.execute("SELECT key, value FROM settings"):
                out[k] = json.loads(v)
        return out

    def set_settings(self, values: dict) -> None:
        with self.lock:
            self.db.executemany(
                "INSERT OR REPLACE INTO settings VALUES (?, ?)",
                [(k, json.dumps(v)) for k, v in values.items()],
            )
            self.db.commit()

    # icons
    def add_icon(self, path: str) -> str:
        p = Path(path)
        ext = p.suffix.lower()
        if ext not in ICON_EXTS:
            raise VmcError(_("Unsupported image type: {ext}").format(ext=ext))
        blob = p.read_bytes()
        if len(blob) > 8 * 1024 * 1024:
            raise VmcError(_("The image is too large."))
        name = hashlib.sha256(blob).hexdigest()[:32] + ext
        dest = self.icon_dir / name
        if not dest.exists():
            dest.write_bytes(blob)
        return "user:" + name

    def icon_path(self, ref: str) -> Optional[Path]:
        if not ref.startswith("user:"):
            return None
        name = os.path.basename(ref[5:])
        p = self.icon_dir / name
        return p if p.is_file() else None

    def gc_icons(self) -> None:
        used = {c.icon[5:] for c in self.contacts.values() if c.icon.startswith("user:")}
        used |= {g.icon[5:] for g in self.groups.values() if g.icon.startswith("user:")}
        for p in self.icon_dir.iterdir():
            if p.name not in used:
                p.unlink()

    # history
    def add_log(self, contact, name, endpoint, route, started) -> int:
        with self.lock:
            cur = self.db.execute(
                "INSERT INTO connlog(contact, name, endpoint, route, started) VALUES (?,?,?,?,?)",
                (contact, name, endpoint, route, started),
            )
            self.db.commit()
            return cur.lastrowid

    def finish_log(self, lid: int, ended: float, status: int, detail: str = "") -> None:
        with self.lock:
            self.db.execute(
                "UPDATE connlog SET ended=?, status=?, detail=? WHERE id=?",
                (ended, status, detail, lid),
            )
            self.db.commit()

    def logs(self, contact: str = "", limit: int = 500) -> list:
        sql = "SELECT id, contact, name, endpoint, route, started, ended, status, detail FROM connlog"
        args: tuple = ()
        if contact:
            sql += " WHERE contact=?"
            args = (contact,)
        sql += " ORDER BY started DESC LIMIT ?"
        with self.lock:
            return [ConnectionLog(*r) for r in self.db.execute(sql, args + (limit,))]

    def prune_logs(self, before: float, keep: int) -> None:
        with self.lock:
            self.db.execute("DELETE FROM connlog WHERE started < ?", (before,))
            self.db.execute(
                "DELETE FROM connlog WHERE id NOT IN (SELECT id FROM connlog ORDER BY started DESC LIMIT ?)",
                (keep,),
            )
            self.db.commit()

    def clear_logs(self) -> None:
        with self.lock:
            self.db.execute("DELETE FROM connlog")
            self.db.commit()

    def add_samples(self, samples: list) -> None:
        if not samples:
            return
        with self.lock:
            self.db.executemany(
                "INSERT INTO samples VALUES (?,?,?,?)",
                [(s.contact, s.time, s.state, s.latency) for s in samples],
            )
            self.db.commit()

    def samples(self, contact: str, since: float = 0) -> list:
        with self.lock:
            rows = self.db.execute(
                "SELECT contact, time, state, latency FROM samples WHERE contact=? AND time>=? ORDER BY time",
                (contact, since),
            ).fetchall()
        return [StateSample(*r) for r in rows]

    def compact_samples(self, now: float, days: int) -> None:
        """Drop old samples and thin out samples older than a day to one per hour."""
        with self.lock:
            self.db.execute("DELETE FROM samples WHERE time < ?", (now - days * 86400,))
            self.db.execute(
                """DELETE FROM samples WHERE time < ? AND rowid NOT IN (
                    SELECT min(rowid) FROM samples WHERE time < ?
                    GROUP BY contact, state, CAST(time / 3600 AS INTEGER))""",
                (now - 86400, now - 86400),
            )
            self.db.commit()
