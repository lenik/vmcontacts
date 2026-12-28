# Copyright (C) 2026 Lenik <vmcontacts@bodz.net>
# SPDX-License-Identifier: AGPL-3.0-or-later

from __future__ import annotations

import copy
from dataclasses import dataclass

from . import kdp, protocols, providers
from .model import Contact, Endpoint, ProviderAccount


@dataclass
class SyncResult:
    added: int = 0
    updated: int = 0
    stale: int = 0


def _mapped(account: ProviderAccount, m: providers.Machine, proto: str):
    pm = m.portmap
    if not pm or account.address == "private" or proto == "docker":
        return None
    p = protocols.REGISTRY.get(proto)
    port = pm.get("ports", {}).get(p.default_port) if p and p.default_port else None
    return (pm["host"], port) if port else None


def _fields(account: ProviderAccount, m: providers.Machine, settings=None) -> dict:
    settings = settings or {}
    proto = account.protocol or m.protocol or protocols.default_for_os(m.os)
    f = {
        "name": m.name,
        "description": m.description,
        "os": m.os,
        "protocol": proto,
        "host": m.address(account.address),
        "port": m.port if proto == m.protocol else 0,
        "user": m.user,
        "options": copy.deepcopy(m.options) if proto == m.protocol else {},
        "metadata": {k: str(v) for k, v in m.metadata.items() if v not in (None, "")},
        "tags": list(m.tags),
        "route": m.route,
        "credential": m.credential,
    }
    mapped = _mapped(account, m, proto)
    if mapped:
        if f["host"] and m.route:
            f["options"]["fallback"] = {"host": f["host"], "port": f["port"], "route": m.route,
                                        "mapped": list(mapped)}
        f["host"], f["port"] = mapped
        f["route"] = m.portmap.get("route") or "direct"
    if m.salt and kdp.enabled(settings):
        f["metadata"]["kdp_salt"] = m.salt
        if proto in kdp.PROTOCOLS and not m.credential:
            f["credential"] = kdp.ref(m.salt)
            f["user"] = settings.get("kdp_login") or f["user"]
    return f


def _extras(m: providers.Machine, settings=None) -> list:
    settings = settings or {}
    out = []
    for x in m.extra:
        e = Endpoint.from_dict(copy.deepcopy(x))
        if m.salt and kdp.enabled(settings) and e.protocol in kdp.PROTOCOLS and not e.credential:
            e.credential = kdp.ref(m.salt)
            e.user = settings.get("kdp_login") or e.user
        out.append(e)
    return out


def to_contact(account: ProviderAccount, m: providers.Machine, settings=None) -> Contact:
    f = _fields(account, m, settings)
    e = Endpoint(protocol=f["protocol"], host=f["host"], port=f["port"], user=f["user"],
                 options=copy.deepcopy(f["options"]), route=f["route"], credential=f["credential"])
    eps = [e] + _extras(m, settings)
    return Contact(name=f["name"], description=f["description"], os=f["os"], group=account.group,
                   tags=list(f["tags"]), metadata=dict(f["metadata"]), endpoints=eps,
                   provider=account.id, external_id=m.external_id, template=m.template,
                   state=m.state, synced=_record(f))


def _record(f: dict) -> dict:
    return {k: v for k, v in f.items() if k not in ("route", "credential")}


def merge(c: Contact, account: ProviderAccount, m: providers.Machine, settings=None) -> Contact:
    """Refresh provider fields that the user has not changed since the last sync."""
    old = c.synced or {}
    new = _fields(account, m, settings)
    if not new["host"] and old.get("host"):
        new["host"] = old["host"]
    for key in ("name", "description", "os"):
        if getattr(c, key) == old.get(key, getattr(c, key)):
            setattr(c, key, new[key])
    if c.endpoints:
        e = c.endpoints[0]
        for key in ("protocol", "host", "port", "user", "options"):
            if getattr(e, key) == old.get(key, getattr(e, key)):
                setattr(e, key, copy.deepcopy(new[key]))
        if new["route"] and e.host == new["host"]:
            e.route = new["route"]
        cred = new["credential"]
        if kdp.is_ref(cred):
            if not e.credential or kdp.is_ref(e.credential):
                if e.protocol == new["protocol"]:
                    e.credential = cred
        elif cred:
            e.credential = cred
        elif kdp.is_ref(e.credential):
            e.credential = ""
    for x in _extras(m, settings):
        tag = x.options.get("provider_extra")
        cur = next((e for e in c.endpoints if e.options.get("provider_extra") == tag), None)
        if cur is None:
            c.endpoints.append(x)
        elif tag in ("ssh", "vnc") and "fallback" in x.options:
            cur.host, cur.port, cur.route = x.host, x.port, x.route
            if x.user:
                cur.user = x.user
            if kdp.is_ref(x.credential) and (not cur.credential or kdp.is_ref(cur.credential)):
                cur.credential = x.credential
            cur.options["fallback"] = x.options["fallback"]
        elif tag == "vnc" and x.route and cur.host == x.host:
            cur.route = x.route
            if kdp.is_ref(x.credential) and (not cur.credential or kdp.is_ref(cur.credential)):
                cur.credential = x.credential
    old_meta = old.get("metadata", {})
    for k, v in new["metadata"].items():
        if k not in c.metadata or c.metadata[k] == old_meta.get(k):
            c.metadata[k] = v
    old_tags = set(old.get("tags", []))
    kept = [t for t in c.tags if t not in old_tags]
    removed = (old_tags - set(c.tags)) | set(old.get("removed_tags", []))
    c.tags = kept + [t for t in new["tags"] if t not in kept and t not in removed]
    new["removed_tags"] = sorted(removed & set(new["tags"]))
    c.synced = _record(new)
    c.stale = False
    c.state = m.state
    return c


def discover(app, account: ProviderAccount) -> list:
    return providers.create(account, app).discover()


def apply(app, account: ProviderAccount, machines: list, selected=None) -> SyncResult:
    """Import the selected machines and reconcile previously imported ones."""
    store = app.store
    res = SyncResult()
    existing = {c.external_id: c for c in store.contacts.values() if c.provider == account.id}
    seen = set()
    changed = []
    settings = store.settings()
    for m in machines:
        seen.add(m.external_id)
        c = existing.get(m.external_id)
        if c is not None:
            changed.append(merge(c, account, m, settings))
            res.updated += 1
        elif selected is None or m.external_id in selected:
            changed.append(to_contact(account, m, settings))
            res.added += 1
    for ext, c in existing.items():
        if ext not in seen and not c.stale:
            c.stale = True
            changed.append(c)
            res.stale += 1
    store.save_contacts(changed)
    app.bus.publish("contacts.changed")
    return res


def sync(app, account: ProviderAccount) -> SyncResult:
    return apply(app, account, discover(app, account))
