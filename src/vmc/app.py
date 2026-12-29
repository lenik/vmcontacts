# Copyright (C) 2026 Lenik <vmcontacts@bodz.net>
# SPDX-License-Identifier: AGPL-3.0-or-later

from __future__ import annotations

from pathlib import Path
from typing import Optional

from . import geoip, kdp
from .bus import EventBus
from .logs import ConnectionLogger
from .model import Contact, VmcError
from .routes import Router
from .sessions import SessionManager
from .store import Store
from .vault import Vault


def resource_dir() -> Path:
    from .plat import bundle_dir

    here = Path(__file__).resolve().parent
    for cand in (bundle_dir() / "icons", here.parent / "icons", here.parent.parent / "data" / "icons"):
        if cand.is_dir():
            return cand
    return here.parent / "icons"


class App:
    def __init__(self, root: Optional[Path] = None, vault: Optional[Vault] = None) -> None:
        self.store = Store(root)
        self.vault = vault or Vault()
        self.vault.settings = self.store.settings
        self.bus = EventBus()
        self.router = Router(self.vault, self.store.settings)
        self.logger = ConnectionLogger(self.store)
        self.sessions = SessionManager(self.store, self.vault, self.bus, self.router, self.logger)
        self.geo = geoip.Detector(self)
        self.sessions.password = self.sudo_password
        self._worker = None
        self._monitor = None
        self._closed = False

    @property
    def worker(self):
        if self._worker is None:
            from .worker import Worker

            self._worker = Worker()
        return self._worker

    @property
    def monitor(self):
        if self._monitor is None:
            from .monitor import Monitor

            self._monitor = Monitor(self)
        return self._monitor

    def credential_refs(self) -> set:
        s = self.store
        refs = {e.credential for c in s.contacts.values() for e in c.endpoints}
        refs |= {h.credential for r in s.routes.values() for h in r.hops}
        refs |= {g.defaults.get("credential", "") for g in s.groups.values()}
        refs |= {a.credential for a in s.accounts.values()}
        settings = s.settings()
        refs |= {settings.get(k, "") for k in kdp.SECRET_SETTINGS}
        refs.add(settings.get("cloud_key", ""))
        return {r for r in refs if r and not kdp.is_ref(r)}

    def password(self, c: Contact) -> str:
        """The contact's stored or kdp-derived default password."""
        e = c.primary
        if e is not None and e.credential and e.protocol != "docker":
            secret = self.vault.get(e.credential)
            if secret:
                return secret
        return kdp.derive(kdp.salt_for(self.store, c), self.store.settings(), self.vault)

    def sudo_password(self, c: Contact) -> str:
        if not self.has_password(c):
            return ""
        try:
            return self.password(c) or ""
        except VmcError:
            return ""

    def has_password(self, c: Contact) -> bool:
        e = c.primary
        if e is not None and e.credential and e.protocol != "docker":
            return True
        return kdp.enabled(self.store.settings()) and bool(kdp.salt_for(self.store, c))

    def gc_credentials(self, before: set) -> None:
        for ref in before - self.credential_refs():
            self.vault.delete(ref)

    def save_contact(self, c: Contact) -> Contact:
        before = self.credential_refs()
        self.store.save_contact(c)
        self.gc_credentials(before)
        self.bus.publish("contacts.changed")
        return c

    def delete_contacts(self, ids) -> None:
        before = self.credential_refs()
        for cid in ids:
            self.store.delete_contact(cid)
        self.gc_credentials(before)
        self.store.gc_icons()
        self.bus.publish("contacts.changed")

    def move(self, ids, group: str) -> None:
        cs = [self.store.contacts[i] for i in ids if i in self.store.contacts]
        for c in cs:
            c.group = group
        self.store.save_contacts(cs)
        self.bus.publish("contacts.changed")

    def tag(self, ids, tags, remove: bool = False) -> None:
        cs = [self.store.contacts[i] for i in ids if i in self.store.contacts]
        for c in cs:
            if remove:
                c.tags = [t for t in c.tags if t not in tags]
            else:
                c.tags += [t for t in tags if t not in c.tags]
        self.store.save_contacts(cs)
        self.bus.publish("contacts.changed")

    def provider_for(self, c: Contact):
        from . import providers

        acc = self.store.accounts.get(c.provider)
        if acc is None:
            raise VmcError("no provider")
        return providers.create(acc, self)

    def power_actions(self, c: Contact) -> tuple:
        acc = self.store.accounts.get(c.provider)
        if acc is None or c.template or c.stale:
            return ()
        from . import providers

        cls = providers.REGISTRY.get(acc.kind)
        return cls.actions if cls else ()

    def power(self, c: Contact, action: str) -> None:
        if action not in self.power_actions(c):
            raise VmcError(f"unsupported action: {action}")
        self.provider_for(c).power(c.external_id, action)
        if self._monitor is not None:
            self._monitor.refresh([c.id])

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self.geo.stop()
        if self._monitor is not None:
            self._monitor.stop()
        self.sessions.shutdown()
        if self._worker is not None:
            self._worker.stop()
        self.store.close()
