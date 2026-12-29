# Copyright (C) 2026 Lenik <vmcontacts@bodz.net>
# SPDX-License-Identifier: AGPL-3.0-or-later

from __future__ import annotations

import asyncio
import logging
import random
import shutil
import socket
import time

from . import importer, plat, protocols, providers
from .sessions import fallback_of
from .model import CONNECTED, OFFLINE, ONLINE, STOPPED, UNKNOWN, StateSample, VmcError

log = logging.getLogger(__name__)


async def tcp_probe(host: str, port: int, timeout: float, banner: bytes = b"") -> float:
    start = time.monotonic()
    reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout)
    try:
        if banner:
            data = await asyncio.wait_for(reader.read(64), timeout)
            if not data.startswith(banner):
                raise OSError("unexpected banner")
        return (time.monotonic() - start) * 1000
    finally:
        writer.close()


async def icmp_probe(host: str, timeout: float) -> float:
    exe = shutil.which("ping")
    if not exe:
        raise OSError("ping not found")
    start = time.monotonic()
    ms = str(max(1, int(timeout * 1000)))
    extra = {}
    if plat.WINDOWS:
        args = ["-n", "1", "-w", ms, host]
        extra["creationflags"] = plat.CREATE_NO_WINDOW
    elif plat.MACOS:
        if ":" in host:
            exe = shutil.which("ping6") or exe
            args = ["-c", "1", host]
        else:
            args = ["-c", "1", "-W", ms, host]
    else:
        args = ["-c", "1", "-W", str(max(1, int(timeout))), host]
    proc = await asyncio.create_subprocess_exec(
        exe, *args, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL, **extra)
    try:
        rc = await asyncio.wait_for(proc.wait(), timeout + 2)
    except asyncio.TimeoutError:
        proc.kill()
        raise
    if rc != 0:
        raise OSError("no reply")
    return (time.monotonic() - start) * 1000


def routed_probe(router, hops, host, port, timeout, banner=b"") -> float:
    tunnel = router.open(hops, (host, port), timeout=timeout)
    try:
        start = time.monotonic()
        with socket.create_connection((tunnel.host, tunnel.port), timeout) as s:
            s.settimeout(timeout)
            if banner:
                data = s.recv(64)
                if not data.startswith(banner):
                    raise OSError("unexpected banner")
            else:
                # A relay accepts locally before dialing, so wait briefly for an early close.
                s.settimeout(min(timeout, 0.5))
                try:
                    if s.recv(1) == b"":
                        raise OSError("closed")
                except socket.timeout:
                    pass
        return (time.monotonic() - start) * 1000
    finally:
        tunnel.close()


class Monitor:
    def __init__(self, app) -> None:
        self.app = app
        self.visible: set = set()
        self.due: dict = {}
        self.fails: dict = {}
        self.inflight: set = set()
        self.provider_due: dict = {}
        self.provider_state: dict = {}
        self.pending: dict = {}
        self.task = None
        self.settings = app.store.settings()
        self._global = None
        self._routes: dict = {}

    def start(self) -> None:
        if self.task is None:
            self.task = self.app.worker.submit(self._main())

    def stop(self) -> None:
        fut = self.task
        self.task = None
        if fut is None:
            return
        fut.cancel()
        try:
            fut.result(timeout=0.4)
        except Exception:
            pass

    def reload(self) -> None:
        self.settings = self.app.store.settings()
        self._global = None
        self._routes.clear()

    def set_visible(self, ids) -> None:
        new = set(ids)
        now = time.monotonic()
        for cid in new - self.visible:
            self.due[cid] = min(self.due.get(cid, now), now + self.settings["interval"])
        self.visible = new

    def state_of(self, c) -> str:
        if self.app.sessions.connected(c.id):
            return CONNECTED
        return c.state

    def interval(self, c) -> float:
        s = self.settings
        base = s["interval"] if (c.favorite or c.id in self.visible) else s["hidden_interval"]
        fails = self.fails.get(c.id, 0)
        if fails > 1:
            base = min(max(base, s["max_backoff"]), base * (2 ** min(fails - 1, 6)))
        return base * random.uniform(0.9, 1.1)

    def refresh(self, ids=None) -> None:
        now = time.monotonic()
        for cid in ids if ids is not None else list(self.app.store.contacts):
            self.due[cid] = now
            self.fails.pop(cid, None)
            c = self.app.store.contacts.get(cid)
            if c is not None and c.provider:
                self.provider_due[c.provider] = now

    async def _main(self) -> None:
        while True:
            try:
                if self.settings.get("monitor", True):
                    self._tick()
                self._flush()
            except Exception:
                log.exception("monitor tick failed")
            await asyncio.sleep(1)

    def _tick(self) -> None:
        now = time.monotonic()
        store = self.app.store
        if self._global is None:
            self._global = asyncio.Semaphore(max(1, int(self.settings["concurrency"])))
        for acc in list(store.accounts.values()):
            if now >= self.provider_due.get(acc.id, 0):
                self.provider_due[acc.id] = now + max(15, self.settings["provider_interval"])
                asyncio.ensure_future(self._provider(acc))
        for c in list(store.contacts.values()):
            if c.id in self.inflight or not store.monitored(c):
                continue
            if now < self.due.get(c.id, 0):
                continue
            self.inflight.add(c.id)
            asyncio.ensure_future(self._check(c.id))

    async def _provider(self, acc) -> None:
        loop = asyncio.get_running_loop()
        try:
            prov = providers.create(acc, self.app)
            if acc.auto_sync:
                machines = await loop.run_in_executor(None, prov.discover)
                importer.apply(self.app, acc, machines)
                states = {m.external_id: m.state for m in machines}
            else:
                states = await loop.run_in_executor(None, prov.status)
        except Exception as e:
            log.info("provider %s: %s", acc.name, e)
            return
        self.provider_state[acc.id] = states
        for c in list(self.app.store.contacts.values()):
            if c.provider == acc.id and c.external_id in states and not c.template:
                st = states[c.external_id]
                if st in (STOPPED, OFFLINE) or not self._probeable(c):
                    self._record(c, st, 0.0)
                elif c.state in (STOPPED, UNKNOWN):
                    self.due[c.id] = time.monotonic()

    def _probeable(self, c) -> bool:
        e = c.primary
        if e is None:
            return False
        try:
            host, port = protocols.get(e.protocol).target(e)
        except VmcError:
            return False
        return bool(host and port)

    async def probe(self, c):
        e = c.primary
        if e is None:
            return UNKNOWN, 0.0
        e = self.app.store.resolve(c, e)
        res = await self._probe(e)
        alt = fallback_of(e) if res[0] == OFFLINE and not e.route else None
        if alt is not None and alt.route in self.app.store.routes:
            sem = self._routes.get(alt.route)
            if sem is None:
                sem = self._routes[alt.route] = asyncio.Semaphore(max(1, int(self.settings["per_route"])))
            async with sem:
                again = await self._probe(alt)
            if again[0] == ONLINE:
                return again
        return res

    async def _probe(self, e):
        try:
            proto = protocols.get(e.protocol)
            host, port = proto.target(e)
            hops = self.app.sessions.hops_for(e)
        except VmcError:
            return UNKNOWN, 0.0
        if not host or not port:
            return UNKNOWN, 0.0
        if proto.id == "ssh" and not hops:
            loop = asyncio.get_running_loop()
            real = await loop.run_in_executor(None, protocols.ssh_config_hostname, host)
            if not real:
                return UNKNOWN, 0.0
            host = real
        mode = self.settings.get("probe", "tcp")
        timeout = float(self.settings.get("timeout", 3))
        banner = proto.banner if mode == "banner" else b""
        try:
            if hops:
                loop = asyncio.get_running_loop()
                lat = await loop.run_in_executor(None, routed_probe, self.app.router, hops, host, port,
                                                 timeout, banner)
            elif mode == "icmp":
                lat = await icmp_probe(host, timeout)
            else:
                lat = await tcp_probe(host, port, timeout, banner)
            return ONLINE, lat
        except (OSError, asyncio.TimeoutError, VmcError):
            return OFFLINE, 0.0

    async def _check(self, cid: str) -> None:
        try:
            c = self.app.store.contacts.get(cid)
            if c is None:
                return
            pstate = self.provider_state.get(c.provider, {}).get(c.external_id) if c.provider else None
            if pstate in (STOPPED, OFFLINE) or (pstate and not self._probeable(c)):
                state, lat = pstate, 0.0
            else:
                route = self.app.store.resolve(c, c.primary).route if c.primary else ""
                sem = None
                if route:
                    sem = self._routes.get(route)
                    if sem is None:
                        sem = self._routes[route] = asyncio.Semaphore(max(1, int(self.settings["per_route"])))
                    await sem.acquire()
                try:
                    async with self._global:
                        state, lat = await self.probe(c)
                finally:
                    if sem is not None:
                        sem.release()
            c = self.app.store.contacts.get(cid)
            if c is None:
                return
            self.fails[cid] = self.fails.get(cid, 0) + 1 if state == OFFLINE else 0
            self._record(c, state, lat)
            self.due[cid] = time.monotonic() + self.interval(c)
        finally:
            self.inflight.discard(cid)

    def _record(self, c, state: str, lat: float) -> None:
        old = c.state
        c.state, c.latency, c.state_time = state, lat, time.time()
        prev = self.pending.get(c.id)
        self.pending[c.id] = (prev[0] if prev else old, c)

    def _flush(self) -> None:
        if not self.pending:
            return
        batch, self.pending = self.pending, {}
        store = self.app.store
        live = [(old, c) for old, c in batch.values() if c.id in store.contacts]
        store.save_states([c for _o, c in live])
        store.add_samples([StateSample(c.id, c.state_time, c.state, c.latency) for _o, c in live])
        changes = [(c, old) for old, c in live if old != c.state]
        self.app.bus.publish("state.updated", ids=[c.id for _o, c in live])
        if changes and self.settings.get("alerts", True):
            alerts = [(c, old) for c, old in changes if old != UNKNOWN and c.state != UNKNOWN]
            if alerts:
                self.app.bus.publish("state.alert", changes=alerts)


def uptime(samples: list, now: float) -> float:
    """Fraction of observed time spent online."""
    total = up = 0.0
    for i, s in enumerate(samples):
        end = samples[i + 1].time if i + 1 < len(samples) else now
        span = max(0.0, end - s.time)
        if s.state == UNKNOWN:
            continue
        total += span
        if s.state == ONLINE:
            up += span
    return up / total if total else 0.0
