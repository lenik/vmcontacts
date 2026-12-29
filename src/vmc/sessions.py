# Copyright (C) 2026 Lenik <vmcontacts@bodz.net>
# SPDX-License-Identifier: AGPL-3.0-or-later

from __future__ import annotations

import dataclasses
import os
import re
import shlex
import socket
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass, field
from typing import Optional

from . import geoip, plat, protocols, routes
from . import validate as V
from .i18n import _
from .model import Contact, Endpoint, PortForward, VmcError, new_id

_FWD = re.compile(r"^[A-Za-z0-9_.:\[\]*-]+$")


def fallback_of(e: Endpoint):
    """The bridged alternative of a port-mapped endpoint, if it still applies."""
    fb = e.options.get("fallback")
    if not isinstance(fb, dict) or not fb.get("host") or not fb.get("route"):
        return None
    if list(fb.get("mapped") or []) != [e.host, e.port]:
        return None
    alt = Endpoint.from_dict(dataclasses.asdict(e))
    alt.host, alt.port, alt.route = fb["host"], int(fb.get("port") or 0), fb["route"]
    alt.options.pop("fallback", None)
    return alt


def reachable(host: str, port: int, timeout: float = 3) -> bool:
    try:
        with socket.create_connection((host, port), timeout):
            return True
    except OSError:
        return False


@dataclass
class Session:
    contact: str
    name: str
    protocol: str
    proc: subprocess.Popen
    id: str = field(default_factory=new_id)
    started: float = field(default_factory=time.time)
    log_id: Optional[int] = None
    cleanup: list = field(default_factory=list)
    done: threading.Event = field(default_factory=threading.Event)
    status: Optional[int] = None
    kind: str = "session"

    def stop(self) -> None:
        if self.proc.poll() is None:
            self.proc.terminate()


class SessionManager:
    def __init__(self, store, vault, bus, router, logger) -> None:
        self.store = store
        self.vault = vault
        self.bus = bus
        self.router = router
        self.logger = logger
        self.active: dict = {}
        self.lock = threading.Lock()
        self.password = lambda c: ""

    def hops_for(self, e: Endpoint) -> list:
        if not e.route:
            return []
        r = self.store.routes.get(e.route)
        if r is None:
            raise VmcError(_("The route for this endpoint no longer exists."))
        return list(r.hops)

    def endpoint(self, c: Contact, e: Endpoint) -> Endpoint:
        """Resolve an endpoint, falling back to its bridge when the direct port is unreachable."""
        e = self.store.resolve(c, e)
        other = e.options.get("alt_host") if e.protocol == "rdp" and not e.route else ""
        if other:
            other = V.host(other)
            port = protocols.get("rdp").target(e)[1]
            if reachable(other, port, float(self.store.settings().get("timeout", 3))):
                e.host = other
                e.options.pop("fallback", None)
                return e
        alt = fallback_of(e)
        if alt is None or e.route or alt.route not in self.store.routes:
            return e
        proto = protocols.get(e.protocol)
        host, port = proto.target(e)
        if proto.id == "ssh":
            host = protocols.ssh_config_hostname(host)
            if not host:
                return e
        timeout = float(self.store.settings().get("timeout", 3))
        return e if reachable(host, port, timeout) else alt

    def connected(self, cid: str) -> bool:
        with self.lock:
            return any(s.contact == cid and s.kind == "session" for s in self.active.values())

    def sessions(self) -> list:
        with self.lock:
            return list(self.active.values())

    def prepare(self, c: Contact, index: int = 0, sudo: bool = False):
        if not c.endpoints:
            raise VmcError(_("{name} has no endpoints.").format(name=c.name))
        if not 0 <= index < len(c.endpoints):
            raise VmcError(_("No such endpoint."))
        e = geoip.apply_preference(c, self.endpoint(c, c.endpoints[index]))
        if sudo and e.protocol == "ssh":
            e.options["sudo"] = True
        proto = protocols.get(e.protocol)
        host, port = proto.target(e)
        hops = self.hops_for(e)
        settings = self.store.settings()
        secret = self.vault.get(e.credential) if e.credential else None
        ctx = protocols.Context(
            endpoint=e, host=host, port=port, settings=settings, secret=secret,
            askpass=routes.askpass_env, title=c.name, original_host=host,
        )
        cleanup: list = []
        try:
            if hops and host:
                if proto.forward:
                    if not port:
                        raise VmcError(_("A port is required to use a route."))
                    tunnel = self.router.open(hops, (host, port))
                    cleanup.append(tunnel.close)
                    ctx.host, ctx.port = tunnel.host, tunnel.port
                else:
                    ctx.ssh_opts, cl = self.router.ssh_options(hops)
                    cleanup += cl
            launch = proto.build(ctx)
        except BaseException:
            for fn in cleanup:
                fn()
            raise
        launch.cleanup = cleanup + launch.cleanup
        return e, proto, hops, launch

    def _spawn(self, c: Contact, proto_id: str, launch, endpoint: str, route: str,
               inline: bool = False, kind: str = "session") -> Session:
        argv = list(launch.argv)
        console = False
        if launch.terminal and not inline:
            try:
                prefix = protocols.terminal_prefix(self.store.settings())
                if len(prefix) == 1 and os.path.basename(prefix[0]) == "kitty":
                    prefix += ["--title", c.name]
                if prefix == [protocols.CONSOLE]:
                    console = True
                elif prefix == [protocols.MAC_TERMINAL]:
                    argv = protocols.mac_terminal(argv, launch, c.name)
                else:
                    argv = prefix + argv
            except VmcError:
                for fn in launch.cleanup:
                    fn()
                raise
        env = dict(os.environ)
        env.update(launch.env)
        kwargs = {"env": env}
        if launch.stdin is not None:
            kwargs["stdin"] = subprocess.PIPE
        elif not inline:
            kwargs["stdin"] = subprocess.DEVNULL
        if console:
            kwargs = {"env": env, "creationflags": plat.CREATE_NEW_CONSOLE}
        elif not inline:
            kwargs["stdout"] = subprocess.DEVNULL
            kwargs["stderr"] = subprocess.DEVNULL
            kwargs["start_new_session"] = True
        try:
            proc = subprocess.Popen(argv, **kwargs)
        except OSError as err:
            for fn in launch.cleanup:
                fn()
            raise VmcError(_("Cannot start {name}: {error}").format(name=argv[0], error=err))
        if launch.stdin is not None:
            try:
                proc.stdin.write(launch.stdin)
                proc.stdin.close()
            except OSError:
                pass
        lid = self.logger.start(c, endpoint, route)
        s = Session(c.id, c.name, proto_id, proc, log_id=lid, cleanup=launch.cleanup, kind=kind)
        with self.lock:
            self.active[s.id] = s
        self.bus.publish("session.started", session=s)
        threading.Thread(target=self._wait, args=(s,), daemon=True).start()
        return s

    def _wait(self, s: Session) -> None:
        s.status = s.proc.wait()
        for fn in reversed(s.cleanup):
            try:
                fn()
            except Exception:
                pass
        try:
            self.logger.finish(s.log_id, s.status)
        except Exception:
            pass
        with self.lock:
            self.active.pop(s.id, None)
        s.done.set()
        self.bus.publish("session.ended", session=s)

    def connect(self, c: Contact, index: int = 0, inline: bool = False, sudo: bool = False) -> Session:
        e, proto, hops, launch = self.prepare(c, index, sudo)
        s = self._spawn(c, proto.id, launch, proto.describe(e), routes.describe(hops), inline)
        if c.id in self.store.contacts:
            c.last_used = time.time()
            self.store.save_contact(c)
            self.bus.publish("contacts.changed")
        return s

    def quick_connect(self, target: str, inline: bool = False) -> Session:
        scheme, user, host, port = V.parse_target(target)
        proto = protocols.get(scheme)
        c = Contact(name=host, endpoints=[Endpoint(protocol=proto.id, host=host, port=port, user=user)])
        return self.connect(c, inline=inline)

    def ssh_endpoint(self, c: Contact) -> int:
        ssh = [i for i, e in enumerate(c.endpoints) if e.protocol == "ssh"]
        for i in ssh:
            if c.endpoints[i].options.get("provider_extra") != "console":
                return i
        if ssh:
            return ssh[0]
        raise VmcError(_("{name} has no SSH endpoint.").format(name=c.name))

    def ssh_context(self, c: Contact):
        e = self.endpoint(c, c.endpoints[self.ssh_endpoint(c)])
        host, port = protocols.get("ssh").target(e)
        hops = self.hops_for(e)
        settings = self.store.settings()
        secret = self.vault.get(e.credential) if e.credential else None
        opts, cleanup = self.router.ssh_options(hops)
        opts = opts + routes.multiplex_opts(
            f"{e.user}@{host}:{port}|{routes.describe(hops)}", settings.get("ssh_multiplex", True)
        )
        ctx = protocols.Context(endpoint=e, host=host, port=port, settings=settings, secret=secret,
                                askpass=routes.askpass_env, ssh_opts=opts, title=c.name, original_host=host)
        return ctx, hops, cleanup

    def host_key(self, c: Contact) -> dict:
        """Fetch the SSH host key of a contact without trusting it."""
        ctx, _hops, cleanup = self.ssh_context(c)
        fd, path = tempfile.mkstemp(prefix="vmc-kh-")
        os.close(fd)
        try:
            argv = protocols.ssh_base(ctx).argv
            argv[1:1] = ["-o", "ControlMaster=no", "-o", "ControlPath=none",
                         "-o", "StrictHostKeyChecking=accept-new", "-o", f"UserKnownHostsFile={plat.ssh_path(path)}",
                         "-o", f"GlobalKnownHostsFile={os.devnull}", "-o", "BatchMode=yes",
                         "-o", "PreferredAuthentications=none", "-o", "ConnectTimeout=10"]
            argv += ["--", ctx.host, "true"]
            try:
                r = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, timeout=30)
            except subprocess.TimeoutExpired:
                raise VmcError(_("SSH command timed out."))
            except OSError as err:
                raise VmcError(str(err))
            with open(path) as f:
                lines = f.read().strip()
            if not lines:
                raise VmcError(r.stderr.decode(errors="replace").strip() or _("Host key verification failed."))
            fp = subprocess.run(["ssh-keygen", "-lf", path], capture_output=True, timeout=10)
            parts = fp.stdout.decode(errors="replace").split()
            fingerprint = f"{parts[-1].strip('()')} {parts[1]}" if len(parts) >= 3 else lines
            return {"host": V.hostport(ctx.host, ctx.port), "fingerprint": fingerprint, "lines": lines}
        finally:
            os.unlink(path)
            for fn in cleanup:
                fn()

    def trust_host_key(self, c: Contact, key: dict) -> None:
        ctx, _hops, cleanup = self.ssh_context(c)
        try:
            argv = protocols.ssh_base(ctx).argv
            argv[1:1] = ["-G"]
            r = subprocess.run(argv + ["--", ctx.host], stdin=subprocess.DEVNULL, capture_output=True, timeout=10)
            target = os.path.expanduser("~/.ssh/known_hosts")
            for line in r.stdout.decode(errors="replace").splitlines():
                if line.startswith("userknownhostsfile "):
                    target = os.path.expanduser(line.split()[1])
                    break
            os.makedirs(os.path.dirname(target), mode=0o700, exist_ok=True)
            prefix = ""
            if os.path.exists(target) and os.path.getsize(target):
                with open(target, "rb") as f:
                    f.seek(-1, os.SEEK_END)
                    prefix = "" if f.read(1) == b"\n" else "\n"
            fd = os.open(target, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
            with os.fdopen(fd, "a") as f:
                f.write(prefix + key["lines"] + "\n")
        finally:
            for fn in cleanup:
                fn()

    def open_forward(self, fwd: PortForward) -> Session:
        c = self.store.contacts.get(fwd.contact)
        if c is None:
            raise VmcError(_("The contact for this forward no longer exists."))
        if fwd.kind not in ("L", "R", "D") or not _FWD.match(fwd.spec or ""):
            raise VmcError(_("Invalid port forward: {value}").format(value=fwd.spec))
        ctx, hops, cleanup = self.ssh_context(c)
        # A dedicated connection keeps the forward's lifetime tied to this process.
        launch = protocols.ssh_base(ctx)
        launch.argv = ["ssh", "-o", "ControlMaster=no", "-o", "ControlPath=none",
                       "-o", "ExitOnForwardFailure=yes", "-N", f"-{fwd.kind}", fwd.spec] + launch.argv[1:] + ["--", ctx.host]
        launch.cleanup = cleanup + launch.cleanup
        return self._spawn(c, "ssh", launch, f"-{fwd.kind} {fwd.spec} @ {ctx.host}",
                           routes.describe(hops), kind="forward")

    def run_ssh(self, c: Contact, command: list, timeout: float = 30) -> str:
        ctx, _hops, cleanup = self.ssh_context(c)
        try:
            launch = protocols.ssh_base(ctx)
            argv = launch.argv[:]
            if not ctx.secret:
                argv[1:1] = ["-o", "BatchMode=yes"]
            argv += ["--", ctx.host, shlex.join(command)]
            env = dict(os.environ)
            env.update(launch.env)
            try:
                r = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, env=env, timeout=timeout)
            except subprocess.TimeoutExpired:
                raise VmcError(_("SSH command timed out."))
            except OSError as err:
                raise VmcError(str(err))
            if r.returncode != 0:
                raise VmcError(r.stderr.decode(errors="replace").strip() or f"ssh exited {r.returncode}")
            return r.stdout.decode(errors="replace")
        finally:
            for fn in cleanup:
                fn()

    def shutdown(self) -> None:
        for s in self.sessions():
            if s.kind == "forward" or s.cleanup:
                s.stop()
                s.done.wait(0.4)


def check_forward(spec: str) -> str:
    if not _FWD.match(spec or ""):
        raise VmcError(_("Invalid port forward: {value}").format(value=spec))
    return spec
