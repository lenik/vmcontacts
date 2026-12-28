# Copyright (C) 2026 Lenik <vmcontacts@bodz.net>
# SPDX-License-Identifier: AGPL-3.0-or-later

from __future__ import annotations

import time
from typing import Optional


class ConnectionLogger:
    """Records connection metadata only: who, where, when and the exit status."""

    def __init__(self, store) -> None:
        self.store = store

    def start(self, contact, endpoint: str, route: str) -> Optional[int]:
        if not self.store.settings().get("log_connections"):
            return None
        return self.store.add_log(contact.id, contact.name, endpoint, route, time.time())

    def finish(self, lid: Optional[int], status: int, detail: str = "") -> None:
        if lid is not None:
            self.store.finish_log(lid, time.time(), status, detail)

    def prune(self) -> None:
        s = self.store.settings()
        now = time.time()
        self.store.prune_logs(now - int(s["log_days"]) * 86400, int(s["log_max"]))
        self.store.compact_samples(now, int(s["history_days"]))
