# Copyright (C) 2026 Lenik <vmcontacts@bodz.net>
# SPDX-License-Identifier: AGPL-3.0-or-later

from __future__ import annotations

import shlex

from .model import OFFLINE, Contact

ALIASES = {"down": OFFLINE, "up": "online"}


def parse(query: str):
    try:
        tokens = shlex.split(query)
    except ValueError:
        tokens = query.split()
    words, filters = [], []
    for tok in tokens:
        neg = tok.startswith("-") and len(tok) > 1
        body = tok[1:] if neg else tok
        key, sep, val = body.partition(":")
        if sep and val and (key in KEYS or key.startswith("meta.")):
            filters.append((key, val.lower(), neg))
        elif neg:
            filters.append(("text", body.lower(), True))
        else:
            words.append(body)
    return words, filters


KEYS = {"tag", "state", "os", "proto", "protocol", "group", "host", "user", "is", "provider", "ip", "region", "country"}


def _match(store, c: Contact, key: str, val: str, state: str) -> bool:
    if key == "tag":
        return any(t.lower() == val for t in list(c.tags) + store.inherited_tags(c.group))
    if key == "state":
        return state == ALIASES.get(val, val)
    if key == "os":
        from .distro import family
        return c.os.lower() == val or family(c.os) == val
    if key in ("proto", "protocol"):
        return any(e.protocol == val for e in c.endpoints)
    if key == "group":
        return val in store.group_path(c.group).lower()
    if key == "host":
        return any(val in e.host.lower() for e in c.endpoints)
    if key == "ip":
        from .geoip import contact_ips, public_ip
        return val in public_ip(c) or any(val in ip for ip in contact_ips(c))
    if key in ("region", "country"):
        from .geoip import region_text
        return val == (c.geo or {}).get("code", "").lower() or val in region_text(c).lower()
    if key == "user":
        return any(store.resolve(c, e).user.lower() == val for e in c.endpoints)
    if key == "provider":
        a = store.accounts.get(c.provider)
        return bool(a) and (a.kind == val or val in a.name.lower())
    if key == "is":
        return {
            "favorite": c.favorite,
            "stale": c.stale,
            "template": c.template,
            "imported": bool(c.provider),
        }.get(val, False)
    if key.startswith("meta."):
        mk = key[5:]
        for k, v in {**store.inherited_metadata(c.group), **c.metadata}.items():
            if k.lower() == mk:
                return val in str(v).lower()
        return False
    if key == "text":
        from .store import search_text

        return val in search_text(c).lower()
    return False


def search(store, query: str, contacts=None, state_of=None) -> list:
    words, filters = parse(query)
    pool = list(store.contacts.values()) if contacts is None else list(contacts)
    if words:
        ids = store.text_search(words)
        pool = [c for c in pool if c.id in ids]
    out = []
    for c in pool:
        st = state_of(c) if state_of else c.state
        if all(_match(store, c, k, v, st) != neg for k, v, neg in filters):
            out.append(c)
    return out
