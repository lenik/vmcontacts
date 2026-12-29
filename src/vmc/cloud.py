# Copyright (C) 2026 Lenik <vmcontacts@bodz.net>
# SPDX-License-Identifier: AGPL-3.0-or-later

from __future__ import annotations

import base64
import hashlib
import json
import os
import ssl
import urllib.error
import urllib.request
from typing import Optional

from . import backup
from .i18n import _
from .model import Contact, Group, PortForward, ProviderAccount, Route, VmcError

KINDS = (
    ("groups", Group),
    ("routes", Route),
    ("accounts", ProviderAccount),
    ("forwards", PortForward),
)
LOCAL_SETTINGS = ("cloud_url", "cloud_key", "cloud_rev", "cloud_hash", "cloud_insecure")


def library_hash(data: dict) -> str:
    blob = json.dumps(data, sort_keys=True, ensure_ascii=False).encode()
    return hashlib.sha256(blob).hexdigest()


def library_from_store(store, vault=None) -> dict:
    data = backup.export_data(store)
    settings = dict(data.get("settings") or {})
    for k in LOCAL_SETTINGS:
        settings.pop(k, None)
    data["settings"] = settings
    if vault is not None:
        data = _reveal_secrets(data, vault)
    return data


def _reveal_secrets(data: dict, vault) -> dict:
    from . import kdp

    def reveal(cred: str) -> str:
        if not cred:
            return ""
        if kdp.is_ref(cred):
            return cred
        secret = vault.get(cred)
        return secret or cred

    for contact in data.get("contacts") or []:
        for endpoint in contact.get("endpoints") or []:
            endpoint["credential"] = reveal(endpoint.get("credential") or "")
    for route in data.get("routes") or []:
        for hop in route.get("hops") or []:
            hop["credential"] = reveal(hop.get("credential") or "")
    for group in data.get("groups") or []:
        defaults = group.get("defaults")
        if isinstance(defaults, dict) and defaults.get("credential"):
            defaults["credential"] = reveal(defaults.get("credential") or "")
    for account in data.get("accounts") or []:
        account["credential"] = reveal(account.get("credential") or "")
    return data


def _stash_secrets(library: dict, vault) -> dict:
    from . import kdp

    def stash(cred: str) -> str:
        if not cred or kdp.is_ref(cred):
            return cred
        if vault.get(cred):
            return cred
        return vault.put(cred)

    for contact in library.get("contacts") or []:
        for endpoint in contact.get("endpoints") or []:
            endpoint["credential"] = stash(endpoint.get("credential") or "")
    for route in library.get("routes") or []:
        for hop in route.get("hops") or []:
            hop["credential"] = stash(hop.get("credential") or "")
    return library


def apply_tombstones(store, tombstones) -> None:
    for t in tombstones or []:
        kind, oid = t.get("kind"), t.get("id")
        if not oid:
            continue
        if kind == "contacts" and oid in store.contacts:
            store.delete_contact(oid)
        elif kind == "groups" and oid in store.groups:
            store.delete_group(oid)
        elif kind in ("routes", "accounts", "forwards") and oid in getattr(store, kind):
            store.delete(kind, oid)


def _import_icons(store, icons: dict) -> None:
    for name, blob in (icons or {}).items():
        safe = os.path.basename(name)
        if safe and safe == name:
            (store.icon_dir / safe).write_bytes(base64.b64decode(blob))


def replace_library(store, remote: dict, vault=None) -> None:
    if not isinstance(remote, dict) or remote.get("format") != backup.FORMAT:
        raise VmcError(_("The cloud library is not a vmcontacts backup."))
    if vault is not None:
        remote = _stash_secrets(remote, vault)
    _import_icons(store, remote.get("icons") or {})
    remote_ids = {d.get("id") for d in remote.get("contacts") or [] if d.get("id")}
    for cid in list(store.contacts):
        if cid not in remote_ids:
            store.delete_contact(cid)
    for kind, cls in KINDS:
        table = getattr(store, kind)
        keep = {d.get("id") for d in remote.get(kind) or [] if d.get("id")}
        for oid in list(table):
            if oid not in keep:
                if kind == "groups":
                    store.delete_group(oid)
                else:
                    store.delete(kind, oid)
        for d in remote.get(kind) or []:
            store.save(kind, cls.from_dict(d))
    store.save_contacts([Contact.from_dict(d) for d in remote.get("contacts") or []])


def merge_library(store, remote: dict, vault=None) -> None:
    if not isinstance(remote, dict) or remote.get("format") != backup.FORMAT:
        raise VmcError(_("The cloud library is not a vmcontacts backup."))
    if vault is not None:
        remote = _stash_secrets(remote, vault)
    _import_icons(store, remote.get("icons") or {})
    for kind, cls in KINDS:
        table = getattr(store, kind)
        for d in remote.get(kind) or []:
            if d.get("id") and d["id"] not in table:
                store.save(kind, cls.from_dict(d))
    missing = [Contact.from_dict(d) for d in remote.get("contacts") or [] if d.get("id") not in store.contacts]
    if missing:
        store.save_contacts(missing)


class Client:
    def __init__(self, url: str, key: str, insecure: bool = True) -> None:
        self.url = url.rstrip("/")
        self.key = key
        self.insecure = insecure

    def _ctx(self):
        if self.url.startswith("https://") and self.insecure:
            ctx = ssl.create_default_context()
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
            return ctx
        return None

    def request(self, method: str, path: str, body: Optional[dict] = None) -> dict:
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(
            self.url + path,
            data=data,
            method=method,
            headers={
                "Authorization": "Bearer " + self.key,
                "Content-Type": "application/json",
                "User-Agent": "vmcontacts-desktop",
                "X-VMC-App": "vmcontacts-desktop",
                "X-VMC-Version": os.environ.get("VMCONTACTS_VERSION", "dev"),
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=30, context=self._ctx()) as resp:
                raw = resp.read().decode() or "{}"
        except urllib.error.HTTPError as e:
            detail = e.read().decode()
            try:
                msg = json.loads(detail).get("error") or detail
            except ValueError:
                msg = detail or str(e)
            raise VmcError(msg) from e
        except urllib.error.URLError as e:
            raise VmcError(_("Cannot reach the cloud backend: {error}").format(error=e.reason)) from e
        return json.loads(raw)

    def snapshot(self, since: int = 0) -> dict:
        return self.request("GET", f"/api/v1/library?since={since}")

    def put(self, library: dict) -> dict:
        return self.request("PUT", "/api/v1/library", {"library": library})


def client_from_app(app) -> Client:
    s = app.store.settings()
    url = (s.get("cloud_url") or "").strip()
    ref = s.get("cloud_key") or ""
    key = app.vault.get(ref) if ref else ""
    if not url or not key:
        raise VmcError(_("Set the cloud URL and API key in Settings."))
    return Client(url, key, bool(s.get("cloud_insecure", True)))


def sync(app, progress=None) -> dict:
    def note(pct, msg):
        if progress:
            progress(pct, msg)

    note(5, _("Syncing with cloud…"))
    client = client_from_app(app)
    settings = app.store.settings()
    since = int(settings.get("cloud_rev") or 0)
    last_hash = settings.get("cloud_hash") or ""
    local = library_from_store(app.store, app.vault)
    unchanged = bool(last_hash) and library_hash(local) == last_hash
    note(20, _("Fetching cloud library…"))
    snap = client.snapshot(since)
    remote = snap.get("library") or {}
    note(45, _("Applying cloud library…"))
    apply_tombstones(app.store, snap.get("tombstones") or [])
    if unchanged or (not last_hash and not local.get("contacts") and remote.get("contacts")):
        replace_library(app.store, remote, app.vault)
    else:
        merge_library(app.store, remote, app.vault)
    note(70, _("Uploading cloud library…"))
    pushed = client.put(library_from_store(app.store, app.vault))
    note(90, _("Saving cloud revision…"))
    app.store.set_settings({
        "cloud_rev": int(pushed.get("rev") or 0),
        "cloud_hash": library_hash(library_from_store(app.store, app.vault)),
    })
    app.bus.publish("contacts.changed")
    note(100, _("Synced {n} contacts (rev {rev}).").format(
        n=len(app.store.contacts), rev=int(pushed.get("rev") or 0)))
    return {"rev": int(pushed.get("rev") or 0), "contacts": len(app.store.contacts)}
