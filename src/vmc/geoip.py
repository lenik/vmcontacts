# Copyright (C) 2026 Lenik <vmcontacts@bodz.net>
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Public address and region detection for contacts."""

from __future__ import annotations

import copy
import ipaddress
import json
import shutil
import socket
import subprocess
import threading
from urllib import request
from urllib.parse import urlsplit, urlunsplit

from . import validate as V
from .model import Contact, Endpoint

_cache: dict = {}
_lock = threading.Lock()


def is_ip(value: str) -> bool:
    try:
        ipaddress.ip_address((value or "").strip("[]"))
        return True
    except ValueError:
        return False


def is_public(value: str) -> bool:
    try:
        return ipaddress.ip_address((value or "").strip("[]")).is_global
    except ValueError:
        return False


def resolve(host: str) -> str:
    host = (host or "").strip("[]")
    if not host:
        return ""
    if is_ip(host):
        return host
    try:
        infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError):
        return ""
    addrs = [i[4][0] for i in infos]
    return next((a for a in addrs if ":" not in a), addrs[0] if addrs else "")


_SERVICES = ("https://get.geojs.io/v1/ip/geo/{ip}.json",
             "https://ipwho.is/{ip}?fields=success,country,country_code,region,city")


def _online(ip: str) -> dict:
    best: dict = {}
    for url in _SERVICES:
        try:
            req = request.Request(url.format(ip=ip), headers={"User-Agent": "vmcontacts"})
            with request.urlopen(req, timeout=5) as r:
                d = json.load(r)
        except (OSError, ValueError):
            continue
        if not isinstance(d, dict) or d.get("success") is False or not d.get("country_code"):
            continue
        info = {"code": d.get("country_code", ""), "country": d.get("country", ""),
                "region": d.get("region", ""), "city": d.get("city", "")}
        if info["region"] or info["city"]:
            return info
        best = best or info
    return best


def _offline(ip: str) -> dict:
    exe = shutil.which("geoiplookup6" if ":" in ip else "geoiplookup")
    if not exe:
        return {}
    try:
        r = subprocess.run([exe, ip], stdin=subprocess.DEVNULL, capture_output=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return {}
    for line in r.stdout.decode(errors="replace").splitlines():
        _h, _s, val = line.partition(": ")
        code, sep, country = val.partition(", ")
        if sep and len(code) == 2:
            return {"code": code, "country": country}
    return {}


def lookup(ip: str, online: bool = True) -> dict:
    if not is_public(ip):
        return {}
    with _lock:
        if ip in _cache:
            return dict(_cache[ip])
    info = {}
    if online:
        try:
            info = _online(ip)
        except (OSError, ValueError):
            info = {}
    if not info:
        info = _offline(ip)
    if info:
        info = {k: v for k, v in info.items() if v}
        info["ip"] = ip
        with _lock:
            _cache[ip] = info
    return dict(info)


def region_text(c: Contact) -> str:
    g = c.geo or {}
    parts = []
    for k in ("country", "region", "city"):
        v = g.get(k)
        if v and v not in parts:
            parts.append(v)
    return ", ".join(parts)


def split_ips(text: str) -> list:
    out = []
    for item in (text or "").replace(";", ",").split(","):
        ip = item.strip()
        if ip and ip not in out:
            out.append(ip)
    return out


def contact_ips(c: Contact) -> list:
    out = []
    for key in ("ips", "public_ips", "private_ips"):
        for ip in split_ips(c.metadata.get(key, "")):
            if ip not in out:
                out.append(ip)
    for ip in (c.public_ip, c.metadata.get("public_ip", ""), c.metadata.get("private_ip", "")):
        if ip and ip not in out:
            out.append(ip)
    return out


def public_ips(c: Contact) -> list:
    """Public addresses of a contact, IPv4 first, without duplicates."""
    found = []
    for ip in split_ips(c.metadata.get("public_ips", "")):
        if is_public(ip) and ip not in found:
            found.append(ip)
    for ip in (c.public_ip, c.metadata.get("public_ip", ""), (c.geo or {}).get("ip", "")):
        if ip and is_public(ip) and ip not in found:
            found.append(ip)
    v4 = [ip for ip in found if ":" not in ip]
    v6 = [ip for ip in found if ":" in ip]
    return v4 + v6


def public_ip(c: Contact) -> str:
    ips = public_ips(c)
    return ips[0] if ips else ""


def public_ip_text(c: Contact) -> str:
    return ", ".join(public_ips(c))


def share_public_ips(store) -> int:
    """Copy every public address onto contacts that are the same machine."""
    contacts = [c for c in store.contacts.values() if not c.template]
    parent = {c.id: c.id for c in contacts}

    def find(cid: str) -> str:
        while parent[cid] != cid:
            parent[cid] = parent[parent[cid]]
            cid = parent[cid]
        return cid

    def union(a: str, b: str) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    by_ip: dict = {}
    by_name: dict = {}
    for c in contacts:
        by_name.setdefault((c.name or "").lower(), []).append(c)
        for ip in public_ips(c):
            prev = by_ip.get(ip)
            if prev:
                union(c.id, prev)
            else:
                by_ip[ip] = c.id
    for c in contacts:
        for e in c.endpoints:
            host = (_endpoint_host(e) or "").strip("[]").lower()
            if not host or is_ip(host):
                continue
            for other in by_name.get(host, []):
                if other.id != c.id:
                    union(c.id, other.id)
    groups: dict = {}
    for c in contacts:
        groups.setdefault(find(c.id), []).append(c)
    changed = []
    for members in groups.values():
        if len(members) < 2:
            continue
        ips = []
        for c in members:
            for ip in public_ips(c):
                if ip not in ips:
                    ips.append(ip)
        v4 = [ip for ip in ips if ":" not in ip]
        v6 = [ip for ip in ips if ":" in ip]
        ips = v4 + v6
        if len(ips) < 2:
            continue
        text = ",".join(ips)
        for c in members:
            dirty = False
            if c.metadata.get("public_ips") != text:
                c.metadata["public_ips"] = text
                dirty = True
            if not c.public_ip:
                c.public_ip = ips[0]
                dirty = True
            if dirty:
                changed.append(c)
    if changed:
        store.save_contacts(changed)
    return len(changed)


def prefers_ip(c: Contact) -> bool:
    if c.prefer_ip is not None:
        return bool(c.prefer_ip)
    return (c.geo or {}).get("code", "").upper() == "CN"


def _endpoint_host(e: Endpoint) -> str:
    if e.protocol == "web" and e.options.get("url"):
        return urlsplit(e.options["url"]).hostname or e.host
    return e.host


def detect_ip(c: Contact) -> str:
    meta = c.metadata.get("public_ip", "")
    known = c.public_ip or (meta if is_public(meta) else "")
    if known:
        return known
    for e in c.endpoints:
        if e.options.get("provider_extra") == "console":
            continue
        ip = resolve(_endpoint_host(e))
        if is_public(ip):
            return ip
    return ""


def update(c: Contact, online: bool = True) -> bool:
    """Refresh c.geo. Returns True when it changed."""
    ip = detect_ip(c)
    old = c.geo or {}
    if not ip:
        return False
    if old.get("ip") == ip and old.get("code") and (old.get("region") or old.get("city") or not online):
        return False
    info = lookup(ip, online) or {"ip": ip}
    if info == old:
        return False
    c.geo = info
    return True


def ip_url(c: Contact, e: Endpoint, url: str) -> str:
    """Replace the host name of an http(s) URL with its IP address."""
    parts = urlsplit(url)
    host = parts.hostname or ""
    if parts.scheme not in ("http", "https") or not host or is_ip(host):
        return url
    try:
        port = parts.port
    except ValueError:
        return url
    ip = ""
    meta = c.metadata.get("public_ip", "")
    known = c.public_ip or (meta if is_public(meta) else "")
    if known and host in (e.host, c.name, *(x.host for x in c.endpoints)):
        ip = known
    ip = ip or resolve(host)
    if not ip:
        return url
    netloc = V.hostport(ip, port) if port else (f"[{ip}]" if ":" in ip else ip)
    if parts.username:
        cred = parts.netloc.rpartition("@")[0]
        netloc = f"{cred}@{netloc}"
    return urlunsplit(parts._replace(netloc=netloc))


def apply_preference(c: Contact, e: Endpoint) -> Endpoint:
    if e.protocol != "web" or not prefers_ip(c):
        return e
    from . import protocols

    web = protocols.get("web")
    try:
        url = web._url(e)
    except Exception:
        return e
    new = ip_url(c, e, url)
    if new != url:
        e.options["url"] = new
        e.host = urlsplit(new).hostname or e.host
    return e


class Detector:
    """Fills in contact regions on a background thread."""

    def __init__(self, app) -> None:
        self.app = app
        self._busy = threading.Lock()
        self._tried: set = set()
        self._again = False
        self._stop = False

    def stop(self) -> None:
        self._stop = True
        self._again = False

    def run(self, force: bool = False) -> None:
        settings = self.app.store.settings()
        if self._stop or not settings.get("geoip", True):
            return
        if not self._busy.acquire(blocking=False):
            self._again = True
            return
        threading.Thread(target=self._work, args=(bool(settings.get("geoip_online", True)), force),
                         daemon=True).start()

    def _work(self, online: bool, force: bool) -> None:
        store = self.app.store
        changed = []
        try:
            for c in list(store.contacts.values()):
                if self._stop:
                    return
                if c.template:
                    continue
                key = (c.id, c.public_ip, c.metadata.get("public_ip", ""),
                       tuple(_endpoint_host(e) for e in c.endpoints))
                if key in self._tried and not force:
                    continue
                self._tried.add(key)
                probe = copy.copy(c)
                if force:
                    probe.geo = {}
                if update(probe, online):
                    with store.lock:
                        cur = store.contacts.get(c.id)
                        if cur is not None and cur.geo != probe.geo:
                            cur.geo = probe.geo
                            store.save_contact(cur)
                            changed.append(cur)
            if changed:
                self.app.bus.publish("contacts.changed")
        except Exception:
            pass
        finally:
            self._busy.release()
            if self._again:
                self._again = False
                try:
                    self.run()
                except Exception:
                    pass
