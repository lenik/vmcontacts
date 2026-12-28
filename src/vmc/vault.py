# Copyright (C) 2026 Lenik <vmcontacts@bodz.net>
# SPDX-License-Identifier: AGPL-3.0-or-later

from __future__ import annotations

import os
from typing import Optional

from . import kdp
from .i18n import _
from .model import VmcError, new_id

SERVICE = "vmcontacts"


class Vault:
    """Stores secrets in the OS keyring. Only references live in the database."""

    def __init__(self, backend=None) -> None:
        self._backend = backend
        self.settings = None
        self._memory: Optional[dict] = None
        if backend is None and os.environ.get("VMCONTACTS_VAULT") == "memory":
            self._memory = {}

    def _kr(self):
        if self._backend is None:
            try:
                import keyring
            except ImportError:
                raise VmcError(_("The keyring module is not installed."))
            self._backend = keyring
        return self._backend

    def available(self) -> bool:
        if self._memory is not None:
            return True
        try:
            kr = self._kr()
            backend = kr.get_keyring() if hasattr(kr, "get_keyring") else kr
            return getattr(backend, "priority", 1) > 0
        except Exception:
            return False

    def put(self, secret: str, ref: str = "") -> str:
        if not ref or kdp.is_ref(ref):
            ref = new_id()
        if self._memory is not None:
            self._memory[ref] = secret
            return ref
        try:
            self._kr().set_password(SERVICE, ref, secret)
        except VmcError:
            raise
        except Exception as e:
            raise VmcError(_("Cannot store secret in the keyring: {error}").format(error=e))
        return ref

    def get(self, ref: str) -> Optional[str]:
        if not ref:
            return None
        if kdp.is_ref(ref):
            return kdp.derive(ref[len(kdp.PREFIX):], self._settings(), self)
        if self._memory is not None:
            return self._memory.get(ref)
        try:
            return self._kr().get_password(SERVICE, ref)
        except VmcError:
            raise
        except Exception as e:
            raise VmcError(_("Cannot read secret from the keyring: {error}").format(error=e))

    def _settings(self) -> dict:
        if self.settings is not None:
            return self.settings()
        from .store import Store

        store = Store()
        try:
            return store.settings()
        finally:
            store.close()

    def delete(self, ref: str) -> None:
        if not ref or kdp.is_ref(ref):
            return
        if self._memory is not None:
            self._memory.pop(ref, None)
            return
        try:
            self._kr().delete_password(SERVICE, ref)
        except Exception:
            pass
