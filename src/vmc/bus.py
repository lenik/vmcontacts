# Copyright (C) 2026 Lenik <vmcontacts@bodz.net>
# SPDX-License-Identifier: AGPL-3.0-or-later

from __future__ import annotations

import logging
import threading
from collections import defaultdict
from typing import Callable

log = logging.getLogger(__name__)


class EventBus:
    def __init__(self) -> None:
        self._subs: dict = defaultdict(list)
        self._lock = threading.Lock()

    def subscribe(self, topic: str, fn: Callable) -> Callable[[], None]:
        with self._lock:
            self._subs[topic].append(fn)

        def unsubscribe() -> None:
            with self._lock:
                if fn in self._subs[topic]:
                    self._subs[topic].remove(fn)

        return unsubscribe

    def publish(self, topic: str, **payload) -> None:
        with self._lock:
            subs = list(self._subs.get(topic, ())) + list(self._subs.get("*", ()))
        for fn in subs:
            try:
                fn(topic, payload)
            except Exception:
                log.exception("event handler failed for %s", topic)
