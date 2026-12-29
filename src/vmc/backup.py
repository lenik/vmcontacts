# Copyright (C) 2026 Lenik <vmcontacts@bodz.net>
# SPDX-License-Identifier: AGPL-3.0-or-later

from __future__ import annotations

import base64
import configparser
import glob
import json
import os
import shlex
from pathlib import Path

from . import kdp
from . import validate as V
from .i18n import _
from .model import Contact, Endpoint, Group, Hop, PortForward, ProviderAccount, Route, VmcError

FORMAT = "vmcontacts"
VERSION = 1


def export_data(store) -> dict:
    icons = {}
    for p in store.icon_dir.iterdir():
        icons[p.name] = base64.b64encode(p.read_bytes()).decode()

    def strip(c: Contact) -> dict:
        d = c.to_dict()
        for e in d["endpoints"]:
            if not kdp.is_ref(e["credential"]):
                e["credential"] = ""
        return d

    routes = []
    for r in store.routes.values():
        d = r.to_dict()
        for h in d["hops"]:
            h["credential"] = ""
        routes.append(d)
    groups = []
    for g in store.groups.values():
        d = g.to_dict()
        d["defaults"].pop("credential", None)
        groups.append(d)
    accounts = []
    for a in store.accounts.values():
        d = a.to_dict()
        d["credential"] = ""
        accounts.append(d)
    settings = store.settings()
    for k in kdp.SECRET_SETTINGS:
        settings[k] = ""
    return {
        "format": FORMAT,
        "version": VERSION,
        "groups": groups,
        "routes": routes,
        "accounts": accounts,
        "contacts": [strip(c) for c in store.contacts.values()],
        "forwards": [f.to_dict() for f in store.forwards.values()],
        "settings": settings,
        "icons": icons,
    }


def export_file(store, path: str) -> int:
    data = export_data(store)
    tmp = Path(path).with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)
    return len(data["contacts"])


def import_data(store, data: dict) -> int:
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        raise VmcError(_("This is not a vmcontacts backup."))
    if int(data.get("version", 0)) > VERSION:
        raise VmcError(_("This backup was made by a newer version."))
    for name, blob in (data.get("icons") or {}).items():
        safe = os.path.basename(name)
        if safe and safe == name:
            (store.icon_dir / safe).write_bytes(base64.b64decode(blob))
    for kind, cls in (("groups", Group), ("routes", Route), ("accounts", ProviderAccount), ("forwards", PortForward)):
        for d in data.get(kind, []):
            store.save(kind, cls.from_dict(d))
    contacts = [Contact.from_dict(d) for d in data.get("contacts", [])]
    store.save_contacts(contacts)
    if data.get("settings"):
        current = store.settings()
        settings = dict(data["settings"])
        for k in kdp.SECRET_SETTINGS:
            settings[k] = current.get(k, "")
        for k in ("cloud_url", "cloud_key", "cloud_rev", "cloud_hash", "cloud_insecure"):
            settings[k] = current.get(k, settings.get(k))
        store.set_settings(settings)
    return len(contacts)


def import_file(store, path: str) -> int:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except ValueError as e:
        raise VmcError(_("Invalid JSON: {error}").format(error=e))
    return import_data(store, data)


def _ssh_blocks(path: Path, depth: int = 0) -> list:
    blocks, cur = [], None
    if depth > 8 or not path.is_file():
        return blocks
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        try:
            parts = shlex.split(line.replace("=", " ", 1) if "=" in line.split()[0] else line)
        except ValueError:
            continue
        if len(parts) < 2:
            continue
        key, vals = parts[0].lower(), parts[1:]
        if key == "include":
            for pat in vals:
                pat = os.path.expanduser(pat)
                if not os.path.isabs(pat):
                    pat = os.path.join(os.path.expanduser("~/.ssh"), pat)
                for inc in sorted(glob.glob(pat)):
                    blocks += _ssh_blocks(Path(inc), depth + 1)
        elif key == "host":
            cur = {"_hosts": vals}
            blocks.append(cur)
        elif key == "match":
            cur = None
        elif cur is not None:
            cur.setdefault(key, vals[0])
    return blocks


def import_ssh_config(store, path: str = "~/.ssh/config", group: str = "") -> int:
    p = Path(os.path.expanduser(path))
    if not p.is_file():
        raise VmcError(_("File not found: {path}").format(path=path))
    blocks = _ssh_blocks(p)
    aliases = {}
    for b in blocks:
        for h in b["_hosts"]:
            if any(ch in h for ch in "*?!"):
                continue
            aliases.setdefault(h, b)

    def hop_for(spec: str) -> Hop:
        _s, u, h, port = V.parse_target(spec)
        b = aliases.get(h, {})
        return Hop("ssh", b.get("hostname", h), port or int(b.get("port", 22)), u or b.get("user", ""),
                   options={"identity": b["identityfile"]} if "identityfile" in b else {})

    existing = {(c.name, c.primary.host) for c in store.contacts.values() if c.primary}
    added = []
    for alias, b in aliases.items():
        host = b.get("hostname", alias)
        if (alias, host) in existing:
            continue
        try:
            V.host(host)
            port = V.port(b.get("port"), 22)
            user = V.user(b.get("user", ""))
        except VmcError:
            continue
        e = Endpoint("ssh", host, port, user)
        if "identityfile" in b:
            e.options["identity"] = b["identityfile"]
        if b.get("forwardagent", "").lower() == "yes":
            e.options["agent"] = True
        jump = b.get("proxyjump")
        if jump and jump.lower() != "none":
            try:
                hops = [hop_for(s) for s in jump.split(",")]
            except (VmcError, ValueError):
                hops = []
            if hops:
                name = f"jump: {jump}"
                r = next((r for r in store.routes.values() if r.name == name), None)
                if r is None:
                    r = store.save("routes", Route(name=name, hops=hops))
                e.route = r.id
        added.append(Contact(name=alias, group=group, endpoints=[e]))
    store.save_contacts(added)
    return len(added)


REMMINA_PROTOCOLS = {"SSH": "ssh", "RDP": "rdp", "VNC": "vnc", "SPICE": "spice", "WWW": "web"}


def import_remmina(store, path: str = "~/.local/share/remmina") -> int:
    p = Path(os.path.expanduser(path))
    files = sorted(p.glob("*.remmina")) if p.is_dir() else [p]
    if not files or not files[0].is_file():
        raise VmcError(_("No Remmina profiles found in {path}.").format(path=path))
    existing = {(c.name, c.primary.host) for c in store.contacts.values() if c.primary}
    added = []
    for f in files:
        cp = configparser.RawConfigParser(strict=False)
        try:
            cp.read(f, encoding="utf-8")
            sec = cp["remmina"]
        except (configparser.Error, KeyError, UnicodeDecodeError):
            continue
        proto = REMMINA_PROTOCOLS.get(sec.get("protocol", "").upper())
        server = sec.get("server", "")
        if not proto or not server:
            continue
        e = Endpoint(proto, user=sec.get("username", ""))
        try:
            if proto == "web":
                e.options["url"] = V.url(server)
                e.host = server.split("/")[2].split(":")[0]
            else:
                _s, _u, e.host, e.port = V.parse_target(server)
        except VmcError:
            continue
        name = sec.get("name") or e.host
        if (name, e.host) in existing:
            continue
        if proto == "rdp" and sec.get("domain"):
            e.options["domain"] = sec["domain"]
        key = sec.get("ssh_privatekey")
        if proto == "ssh" and key:
            e.options["identity"] = key
        if sec.get("ssh_tunnel_enabled") == "1" and sec.get("ssh_tunnel_server"):
            try:
                _s, _u, jh, jp = V.parse_target(sec["ssh_tunnel_server"])
                r = store.save("routes", Route(name=f"jump: {jh}", hops=[
                    Hop("ssh", jh, jp or 22, sec.get("ssh_tunnel_username", ""))]))
                e.route = r.id
            except VmcError:
                pass
        grp = store.ensure_group(sec.get("group", "")) if sec.get("group") else ""
        added.append(Contact(name=name, description=sec.get("notes", ""), group=grp,
                             os="windows" if proto == "rdp" else "linux", endpoints=[e]))
    store.save_contacts(added)
    return len(added)
