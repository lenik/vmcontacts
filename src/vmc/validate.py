# Copyright (C) 2026 Lenik <vmcontacts@bodz.net>
# SPDX-License-Identifier: AGPL-3.0-or-later

from __future__ import annotations

import ipaddress
import re
from urllib.parse import urlsplit

from .i18n import _
from .model import VmcError

_HOST = re.compile(r"^[A-Za-z0-9_](?:[A-Za-z0-9_.-]{0,252})$")
_USER = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.@\\$-]{0,127}$")
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:/@-]{0,254}$")


def host(value: str) -> str:
    v = (value or "").strip()
    if v.startswith("[") and v.endswith("]"):
        v = v[1:-1]
    if ":" in v:
        try:
            ipaddress.IPv6Address(v)
            return v
        except ValueError:
            pass
    elif _HOST.match(v):
        return v
    raise VmcError(_("Invalid host: {value}").format(value=value))


def user(value: str) -> str:
    v = (value or "").strip()
    if v and not _USER.match(v):
        raise VmcError(_("Invalid user name: {value}").format(value=value))
    return v


def port(value, default: int = 0) -> int:
    try:
        p = int(value or default)
    except (TypeError, ValueError):
        raise VmcError(_("Invalid port: {value}").format(value=value))
    if not 0 < p < 65536:
        raise VmcError(_("Invalid port: {value}").format(value=value))
    return p


def name(value: str) -> str:
    v = (value or "").strip()
    if not _NAME.match(v):
        raise VmcError(_("Invalid name: {value}").format(value=value))
    return v


def url(value: str) -> str:
    v = (value or "").strip()
    parts = urlsplit(v)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise VmcError(_("Invalid URL: {value}").format(value=value))
    return v


def hostport(h: str, p: int) -> str:
    return f"[{h}]:{p}" if ":" in h else f"{h}:{p}"


def parse_target(text: str):
    """Parse [scheme://][user@]host[:port]."""
    t = text.strip()
    scheme = "ssh"
    if "://" in t:
        scheme, t = t.split("://", 1)
        scheme = scheme.lower()
    t = t.rstrip("/")
    u = ""
    if "@" in t:
        u, t = t.rsplit("@", 1)
    p = 0
    if t.startswith("["):
        end = t.find("]")
        if end < 0:
            raise VmcError(_("Invalid host: {value}").format(value=text))
        h, rest = t[1:end], t[end + 1 :]
        if rest.startswith(":"):
            p = port(rest[1:])
    elif t.count(":") == 1:
        h, ps = t.split(":")
        p = port(ps)
    else:
        h = t
    return scheme, user(u), host(h), p
