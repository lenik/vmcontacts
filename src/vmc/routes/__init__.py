# Copyright (C) 2026 Lenik <vmcontacts@bodz.net>
# SPDX-License-Identifier: AGPL-3.0-or-later

from __future__ import annotations

import base64
import hashlib
import json
import os
import select
import shlex
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from .. import plat
from .. import validate as V
from ..i18n import N_, _
from ..model import Hop, Option, VmcError

REGISTRY: dict = {}


def register(cls):
    REGISTRY[cls.id] = cls()
    return cls


def get(kind: str):
    try:
        return REGISTRY[kind]
    except KeyError:
        raise VmcError(_("Unknown route type: {name}").format(name=kind))


def _recv_exact(sock: socket.socket, n: int) -> bytes:
    buf = b""
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise VmcError(_("The proxy closed the connection."))
        buf += chunk
    return buf


class HopKind:
    id = ""
    label = ""
    default_port = 0
    options: tuple = ()

    def address(self, hop: Hop):
        return V.host(hop.host), V.port(hop.port, self.default_port)


@register
class SSHHop(HopKind):
    id = "ssh"
    label = "SSH jump"
    default_port = 22
    options = (Option("identity", N_("Identity file")),)


@register
class HTTPHop(HopKind):
    id = "http"
    label = "HTTP proxy"
    default_port = 8080

    def handshake(self, sock, hop: Hop, dest, secret=None) -> None:
        target = V.hostport(*dest)
        req = f"CONNECT {target} HTTP/1.1\r\nHost: {target}\r\n"
        if hop.user:
            token = base64.b64encode(f"{hop.user}:{secret or ''}".encode()).decode()
            req += f"Proxy-Authorization: Basic {token}\r\n"
        sock.sendall((req + "\r\n").encode())
        head = b""
        while not head.endswith(b"\r\n\r\n"):
            b = sock.recv(1)
            if not b:
                raise VmcError(_("The proxy closed the connection."))
            head += b
            if len(head) > 16384:
                raise VmcError(_("Invalid proxy response."))
        status = head.split(b"\r\n", 1)[0].decode("latin-1")
        parts = status.split()
        if len(parts) < 2 or not parts[1].startswith("2"):
            raise VmcError(_("HTTP proxy refused the connection: {status}").format(status=status))


@register
class SOCKSHop(HopKind):
    id = "socks5"
    label = "SOCKS5 proxy"
    default_port = 1080

    def handshake(self, sock, hop: Hop, dest, secret=None) -> None:
        methods = b"\x00\x02" if hop.user else b"\x00"
        sock.sendall(b"\x05" + bytes([len(methods)]) + methods)
        ver, method = _recv_exact(sock, 2)
        if ver != 5 or method == 0xFF:
            raise VmcError(_("SOCKS5 proxy rejected the authentication methods."))
        if method == 2:
            u = hop.user.encode()
            p = (secret or "").encode()
            sock.sendall(b"\x01" + bytes([len(u)]) + u + bytes([len(p)]) + p)
            if _recv_exact(sock, 2)[1] != 0:
                raise VmcError(_("SOCKS5 authentication failed."))
        elif method != 0:
            raise VmcError(_("SOCKS5 proxy rejected the authentication methods."))
        h, p = dest
        try:
            addr = b"\x01" + socket.inet_pton(socket.AF_INET, h)
        except OSError:
            try:
                addr = b"\x04" + socket.inet_pton(socket.AF_INET6, h)
            except OSError:
                raw = h.encode("idna")
                addr = b"\x03" + bytes([len(raw)]) + raw
        sock.sendall(b"\x05\x01\x00" + addr + struct.pack("!H", p))
        _v, rep, _r, atyp = _recv_exact(sock, 4)
        if rep != 0:
            raise VmcError(_("SOCKS5 proxy could not connect (code {code}).").format(code=rep))
        n = {1: 4, 4: 16}.get(atyp)
        if n is None:
            n = _recv_exact(sock, 1)[0]
        _recv_exact(sock, n + 2)


def describe(hops) -> str:
    out = []
    for h in hops:
        k = get(h.kind)
        u = f"{h.user}@" if h.user else ""
        out.append(f"{h.kind}://{u}{V.hostport(h.host, h.port or k.default_port)}")
    return " > ".join(out)


def control_dir() -> Path:
    if plat.WINDOWS:
        d = Path(os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()) / "vmcontacts" / "run"
        d.mkdir(parents=True, exist_ok=True)
        return d
    base = os.environ.get("XDG_RUNTIME_DIR") or tempfile.gettempdir()
    if plat.MACOS and len(base) > 40:
        # Unix socket paths are limited to 104 bytes on macOS.
        base = "/tmp"
    d = Path(base) / f"vmcontacts-{os.getuid()}"
    d.mkdir(mode=0o700, exist_ok=True)
    return d


def multiplex_opts(key: str, enabled: bool = True) -> list:
    if not enabled or plat.WINDOWS:
        return []
    digest = hashlib.sha1(key.encode()).hexdigest()[:16]
    path = control_dir() / f"cm-{digest}"
    return ["-o", "ControlMaster=auto", "-o", f"ControlPath={path}", "-o", "ControlPersist=120"]


def askpass_env(ref: str) -> dict:
    """Point SSH_ASKPASS at a helper that reads the secret from the keyring."""
    pkg = str(Path(__file__).resolve().parents[2])
    if plat.WINDOWS:
        script = control_dir() / "askpass.cmd"
        if plat.FROZEN:
            cmd = f'"{_console_exe()}" --helper askpass'
        else:
            cmd = f'"{sys.executable}" "{Path(__file__).resolve().with_name("helper_main.py")}" askpass'
        body = f"@echo off\r\n{cmd} %*\r\n"
    else:
        script = control_dir() / "askpass"
        if plat.FROZEN:
            cmd = f"{shlex.quote(sys.executable)} --helper askpass"
        else:
            cmd = f"PYTHONPATH={shlex.quote(pkg)} exec {shlex.quote(sys.executable)} -m vmc.routes.helper askpass"
        if plat.FROZEN:
            cmd = "exec " + cmd
        body = f"#!/bin/sh\n{cmd} \"$@\"\n"
    if not script.exists() or script.read_bytes() != body.encode():
        tmp = script.with_suffix(f".{os.getpid()}")
        tmp.write_bytes(body.encode())
        os.chmod(tmp, 0o700)
        os.replace(tmp, script)
    return {"SSH_ASKPASS": str(script), "SSH_ASKPASS_REQUIRE": "force", "VMCONTACTS_ASKPASS_REF": ref}


def _console_exe() -> str:
    exe = Path(sys.executable)
    cli = exe.with_name(exe.stem + "-cli" + exe.suffix)
    return str(cli if cli.exists() else exe)


def helper_cmd(*args) -> list:
    if plat.FROZEN:
        return [_console_exe(), "--helper", *args]
    if plat.WINDOWS:
        return [sys.executable, str(Path(__file__).resolve().with_name("helper_main.py")), *args]
    pkg = str(Path(__file__).resolve().parents[2])
    return ["env", f"PYTHONPATH={pkg}", sys.executable, "-m", "vmc.routes.helper", *args]


def jump_spec(hop: Hop) -> str:
    h, p = get("ssh").address(hop)
    u = V.user(hop.user)
    return (f"{u}@" if u else "") + V.hostport(h, p)


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def relay(a: socket.socket, b: socket.socket) -> None:
    try:
        a.settimeout(None)
        b.settimeout(None)
        while True:
            r, _w, _x = select.select([a, b], [], [], 300)
            for s in r:
                data = s.recv(65536)
                if not data:
                    return
                (b if s is a else a).sendall(data)
    except OSError:
        pass
    finally:
        a.close()
        b.close()


class Relay:
    """Local listener that forwards each connection through a dial function."""

    def __init__(self, dial) -> None:
        self.dial = dial
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(16)
        self.port = self.sock.getsockname()[1]
        self.closed = False
        self.conns: list = []
        self.error = ""
        threading.Thread(target=self._loop, daemon=True).start()

    def _loop(self) -> None:
        while not self.closed:
            try:
                c, _a = self.sock.accept()
            except OSError:
                return
            threading.Thread(target=self._handle, args=(c,), daemon=True).start()

    def _handle(self, c) -> None:
        try:
            up = self.dial()
        except (OSError, VmcError) as e:
            self.error = str(e)
            c.close()
            return
        self.conns.append(c)
        relay(c, up)

    def close(self) -> None:
        self.closed = True
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.sock.close()
        for c in self.conns:
            try:
                c.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


class Tunnel:
    """A local endpoint that reaches a destination through a hop chain."""

    def __init__(self) -> None:
        self.host = "127.0.0.1"
        self.port = 0
        self.closers: list = []

    def close(self) -> None:
        while self.closers:
            fn = self.closers.pop()
            try:
                fn()
            except Exception:
                pass


def _stop(proc: subprocess.Popen) -> None:
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(3)
        except subprocess.TimeoutExpired:
            proc.kill()


_locks: dict = {}
_locks_guard = threading.Lock()


def _master_lock(key: str) -> threading.Lock:
    with _locks_guard:
        return _locks.setdefault(key, threading.Lock())


def _listening(port: int) -> bool:
    """Check whether a local port is bound without connecting to it."""
    with socket.socket() as s:
        try:
            s.bind(("127.0.0.1", port))
        except OSError:
            return True
    return False


class Router:
    def __init__(self, vault, settings_fn) -> None:
        self.vault = vault
        self.settings_fn = settings_fn

    def _secret(self, hop: Hop):
        return self.vault.get(hop.credential) if hop.credential else None

    def _ssh_forward(self, run: list, via, dest, tunnel: Tunnel, timeout: float):
        """Forward to dest through a run of consecutive SSH hops."""
        if not shutil.which("ssh"):
            raise VmcError(_("Client not found: {name}").format(name="ssh"))
        settings = self.settings_fn()
        mux = settings.get("ssh_multiplex", True) and not plat.WINDOWS
        first = run[0]
        fh, fp = get("ssh").address(first)
        env = dict(os.environ)

        if via is not None:
            # The first hop is reached through an earlier tunnel, so go one hop at a time.
            hop = first
            nxt = dest if len(run) == 1 else get("ssh").address(run[1])
            argv = ["ssh", "-p", str(via[1]), "-o", f"HostKeyAlias={fh}"]
            target = via[0]
            rest = run[1:]
        else:
            hop = run[-1]
            target, tp = get("ssh").address(hop)
            argv = ["ssh", "-p", str(tp)]
            if len(run) > 1:
                argv += ["-J", ",".join(jump_spec(h) for h in run[:-1])]
            nxt = dest
            rest = []

        u = V.user(hop.user)
        if u:
            argv += ["-o", f"User={u}"]
        ident = hop.options.get("identity")
        if ident:
            argv += ["-i", os.path.expanduser(ident)]
        if hop.credential:
            env.update(askpass_env(hop.credential))
        else:
            argv += ["-o", "BatchMode=yes"]
        argv += ["-o", f"ConnectTimeout={max(1, int(timeout))}", "-o", "ServerAliveInterval=30"]
        local = _free_port()
        spec = f"127.0.0.1:{local}:{V.hostport(*nxt)}"

        if via is None and mux:
            key = describe(run)
            cpath = str(control_dir() / ("cm-" + hashlib.sha1(key.encode()).hexdigest()[:16]))
            ctl = ["ssh", "-o", f"ControlPath={cpath}"]
            with _master_lock(key):
                if subprocess.run(ctl + ["-O", "check", "--", target], capture_output=True).returncode != 0:
                    master = argv + ["-o", "ControlMaster=yes", "-o", f"ControlPath={cpath}",
                                     "-o", "ControlPersist=120", "-f", "-N", "--", target]
                    with tempfile.TemporaryFile() as errf:
                        try:
                            rc = subprocess.run(master, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                                stderr=errf, env=env, timeout=timeout + 15).returncode
                        except subprocess.TimeoutExpired:
                            raise VmcError(_("SSH tunnel timed out."))
                        if rc != 0:
                            errf.seek(0)
                            msg = errf.read().decode(errors="replace").strip()
                            raise VmcError(_("SSH tunnel failed: {error}").format(error=msg or rc))
            r = subprocess.run(ctl + ["-O", "forward", "-L", spec, "--", target], capture_output=True, timeout=10)
            if r.returncode != 0:
                raise VmcError(_("SSH tunnel failed: {error}").format(error=r.stderr.decode(errors="replace").strip()))
            tunnel.closers.append(lambda: subprocess.run(
                ctl + ["-O", "cancel", "-L", spec, "--", target], capture_output=True, timeout=5))
            return ("127.0.0.1", local)

        argv += ["-o", "ExitOnForwardFailure=yes", "-o", "ControlMaster=no", "-o", "ControlPath=none",
                 "-N", "-L", spec, "--", target]
        errf = tempfile.TemporaryFile()
        proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=errf, env=env)
        tunnel.closers.append(lambda: _stop(proc))
        deadline = time.monotonic() + timeout + 10
        while True:
            if proc.poll() is not None:
                errf.seek(0)
                msg = errf.read().decode(errors="replace").strip()
                errf.close()
                raise VmcError(_("SSH tunnel failed: {error}").format(error=msg or proc.returncode))
            if _listening(local):
                break
            if time.monotonic() > deadline:
                raise VmcError(_("SSH tunnel timed out."))
            time.sleep(0.05)
        errf.close()
        if rest:
            return self._ssh_forward(rest, ("127.0.0.1", local), dest, tunnel, timeout)
        return ("127.0.0.1", local)

    def open(self, hops: list, dest, timeout: float = 10) -> Tunnel:
        tunnel = Tunnel()
        try:
            via = None
            i = 0
            while i < len(hops):
                hop = hops[i]
                kind = get(hop.kind)
                if hop.kind == "ssh":
                    j = i
                    while j < len(hops) and hops[j].kind == "ssh":
                        j += 1
                    nxt = dest if j == len(hops) else get(hops[j].kind).address(hops[j])
                    via = self._ssh_forward(hops[i:j], via, nxt, tunnel, timeout)
                    i = j
                    continue
                upstream = via or kind.address(hop)
                nxt = dest if i + 1 == len(hops) else get(hops[i + 1].kind).address(hops[i + 1])
                secret = self._secret(hop)

                def dial(kind=kind, hop=hop, upstream=upstream, nxt=nxt, secret=secret):
                    s = socket.create_connection(upstream, timeout)
                    try:
                        kind.handshake(s, hop, nxt, secret)
                    except BaseException:
                        s.close()
                        raise
                    return s

                r = Relay(dial)
                tunnel.closers.append(r.close)
                via = ("127.0.0.1", r.port)
                i += 1
            if via is None:
                tunnel.host, tunnel.port = dest
            else:
                tunnel.host, tunnel.port = via
            return tunnel
        except BaseException:
            tunnel.close()
            raise

    def ssh_options(self, hops: list):
        """Return (options, cleanup) for an SSH client that should traverse hops."""
        if not hops:
            return [], []
        for h in hops:
            get(h.kind).address(h)
        if all(h.kind == "ssh" and not h.credential and not h.options.get("identity") for h in hops):
            return ["-J", ",".join(jump_spec(h) for h in hops)], []
        fd, path = tempfile.mkstemp(prefix="vmc-route-", suffix=".json", dir=str(control_dir()))
        with os.fdopen(fd, "w") as f:
            json.dump([h.__dict__ for h in hops], f)
        argv = helper_cmd("connect", path)
        if plat.WINDOWS:
            argv = [plat.local_path(a) for a in argv]
        cmd = plat.join_args(argv) + " %h %p"
        return ["-o", f"ProxyCommand={cmd}"], [lambda: os.path.exists(path) and os.unlink(path)]
