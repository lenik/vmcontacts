# Copyright (C) 2026 Lenik <vmcontacts@bodz.net>
# SPDX-License-Identifier: AGPL-3.0-or-later

from __future__ import annotations

import os
import posixpath
import re
import shlex
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass

from . import plat, protocols
from .distro import is_windows
from .i18n import _
from .model import VmcError

_LS = re.compile(r"^(([dlbcps-])\S*)\s+\S+\s+(\S+)\s+(\S+)\s+(\d+)\s+(\S+\s+\S+\s+\S+)\s+(.+)$")
_MONTHS = {m: i for i, m in enumerate(("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct",
                                        "Nov", "Dec"), start=1)}


class HostKeyError(VmcError):
    def __init__(self, message: str, changed: bool = False) -> None:
        super().__init__(message)
        self.changed = changed


@dataclass
class Entry:
    name: str
    is_dir: bool
    size: int
    mtime: str
    mode: str = ""
    owner: str = ""
    group: str = ""
    link: bool = False
    time: float = 0.0


def quote(path: str) -> str:
    if "\n" in path or "\r" in path:
        raise VmcError("invalid path")
    return '"' + path.replace("\\", "\\\\").replace('"', '\\"') + '"'


def parse_time(text: str, now: float = 0.0) -> float:
    parts = text.split()
    if len(parts) != 3 or parts[0] not in _MONTHS:
        return 0.0
    now = now or time.time()
    cur = time.localtime(now)
    try:
        mon, day = _MONTHS[parts[0]], int(parts[1])
        if ":" in parts[2]:
            hh, mm = (int(x) for x in parts[2].split(":"))
            year = cur.tm_year - (1 if mon > cur.tm_mon else 0)
        else:
            year, hh, mm = int(parts[2]), 0, 0
        return time.mktime((year, mon, day, hh, mm, 0, 0, 0, -1))
    except (ValueError, OverflowError):
        return 0.0


def parse_ls(out: str) -> list:
    entries = []
    for line in out.splitlines():
        m = _LS.match(line.strip())
        if not m:
            continue
        mode, kind, owner, group, size, mtime, name = m.groups()
        name = posixpath.basename(name.rstrip("/"))
        if name in (".", ".."):
            continue
        entries.append(Entry(name, kind == "d", int(size), mtime, mode, owner, group, kind == "l",
                             parse_time(mtime)))
    entries.sort(key=lambda e: (not e.is_dir, e.name.lower()))
    return entries


def _check(r, tool: str) -> None:
    if r.returncode == 0:
        return
    msg = r.stderr.decode(errors="replace").strip() or f"{tool} exited {r.returncode}"
    if "Host key verification failed" in msg or "REMOTE HOST IDENTIFICATION HAS CHANGED" in msg:
        raise HostKeyError(msg, "CHANGED" in msg or "Offending" in msg)
    raise VmcError(msg)


class SudoPasswordError(VmcError):
    pass


_SFTP_SERVERS = ("/usr/lib/openssh/sftp-server", "/usr/libexec/openssh/sftp-server", "/usr/lib/ssh/sftp-server",
                 "/usr/libexec/sftp-server", "/usr/lib/sftp-server", "/usr/lib64/ssh/sftp-server")


class SFTP:
    """Runs batched sftp commands over the contact's SSH settings."""

    def __init__(self, sessions, contact, root: bool = False) -> None:
        self.sessions = sessions
        self.contact = contact
        self.root = root
        self.sudo_password = ""
        self._root_cmd = ""
        self._askdir = ""
        self._ctx = None
        self._cleanup: list = []
        self._lock = threading.Lock()
        self._root_lock = threading.Lock()

    def context(self):
        with self._lock:
            if self._ctx is None:
                self._ctx, _hops, self._cleanup = self.sessions.ssh_context(self.contact)
            return self._ctx

    def close(self) -> None:
        if self._askdir and self._ctx is not None:
            try:
                self._exec("ssh", ["--", self._ctx.host, f"rm -rf {shlex.quote(self._askdir)}"], timeout=10)
            except VmcError:
                pass
        self._askdir = self._root_cmd = ""
        with self._lock:
            for fn in self._cleanup:
                fn()
            self._cleanup = []
            self._ctx = None

    def _exec(self, tool: str, tail: list, data=None, timeout: float = 300) -> str:
        ctx = self.context()
        launch = protocols.ssh_base(ctx, tool)
        argv = launch.argv[:]
        if ctx.secret:
            # -b implies BatchMode, which would disable askpass.
            argv[1:1] = ["-o", "BatchMode=no"]
        else:
            argv[1:1] = ["-o", "BatchMode=yes"]
        argv += tail + (["--", ctx.host] if tool == "sftp" else [])
        env = dict(os.environ)
        env.update(launch.env)
        env["LC_ALL"] = "C"
        try:
            r = subprocess.run(argv, input=data if data is not None else b"",
                               capture_output=True, env=env, timeout=timeout)
        except subprocess.TimeoutExpired:
            raise VmcError(_("{name} timed out.").format(name=tool))
        except OSError as e:
            raise VmcError(str(e))
        _check(r, tool)
        return r.stdout.decode(errors="replace")

    def _ssh(self, command: str, data=None, timeout: float = 30) -> str:
        return self._exec("ssh", ["--", self.context().host, command], data, timeout)

    def _setup_root(self) -> None:
        with self._root_lock:
            if self._root_cmd:
                return
            probe = "for p in " + " ".join(_SFTP_SERVERS) + " $(command -v sftp-server 2>/dev/null) " \
                    "$(awk '$1==\"Subsystem\" && $2==\"sftp\" {print $3}' /etc/ssh/sshd_config 2>/dev/null); " \
                    "do case $p in /*) [ -x $p ] && { echo $p; break; };; esac; done; " \
                    "id -u; command -v sudo >/dev/null && echo sudo || { command -v doas >/dev/null && echo doas; }"
            lines = self._ssh(probe).split()
            server = next((x for x in lines if x.startswith("/")), "")
            if not server:
                raise VmcError(_("No sftp-server was found on the remote host."))
            if "0" in lines:
                self._root_cmd = server
                return
            if "sudo" not in lines:
                if "doas" in lines:
                    try:
                        self._ssh("doas -n true")
                    except HostKeyError:
                        raise
                    except VmcError:
                        raise VmcError(_("doas requires a password. Install sudo on the remote host."))
                    self._root_cmd = f"doas -n {server}"
                    return
                raise VmcError(_("sudo is not available on the remote host."))
            try:
                self._ssh("sudo -n true")
                self._root_cmd = f"sudo -n {server}"
                return
            except HostKeyError:
                raise
            except VmcError:
                pass
            pw = self.sudo_password or self.sessions.password(self.contact)
            if not pw:
                raise SudoPasswordError(_("A sudo password is required."))
            try:
                self._ssh("sudo -S -p '' true", (pw + "\n").encode())
            except HostKeyError:
                raise
            except VmcError:
                self.sudo_password = ""
                raise SudoPasswordError(_("The sudo password was rejected."))
            self.sudo_password = pw
            d = self._ssh('d=$(mktemp -d) && mkfifo -m 600 $d/f && '
                          'printf "#!/bin/sh\\ncat %s/f\\n" $d > $d/a && chmod 700 $d/a && echo $d').strip()
            self._askdir = d
            self._root_cmd = f"SUDO_ASKPASS={shlex.quote(d + '/a')} sudo -A {server}"

    def run(self, commands: list, timeout: float = 300) -> str:
        data = ("\n".join(commands) + "\n").encode()
        if not self.root:
            return self._exec("sftp", ["-b", "-"], data, timeout)
        self._setup_root()
        if not self._askdir:
            return self._exec("sftp", ["-s", self._root_cmd, "-b", "-"], data, timeout)
        fifo = shlex.quote(self._askdir + "/f")
        with self._root_lock:
            feeder = threading.Thread(target=self._feed, args=(fifo,), daemon=True)
            feeder.start()
            try:
                return self._exec("sftp", ["-s", self._root_cmd, "-b", "-"], data, timeout)
            finally:
                feeder.join(1)
                if feeder.is_alive():
                    try:
                        self._ssh(f"timeout 2 cat {fifo} >/dev/null", timeout=5)
                    except VmcError:
                        pass

    def _feed(self, fifo: str) -> None:
        try:
            self._ssh(f"timeout 20 sh -c 'cat > {fifo}'", (self.sudo_password + "\n").encode(), timeout=25)
        except VmcError:
            pass

    def shell(self, command: list, timeout: float = 600) -> str:
        ctx = self.context()
        if self.root:
            self._setup_root()
            if self._askdir:
                return self._exec("ssh", ["--", ctx.host, "sudo -S -p '' " + shlex.join(command)],
                                  (self.sudo_password + "\n").encode(), timeout)
            if self._root_cmd.startswith("sudo"):
                command = ["sudo", "-n", *command]
            elif self._root_cmd.startswith("doas"):
                command = ["doas", "-n", *command]
        return self._exec("ssh", ["--", ctx.host, shlex.join(command)], timeout=timeout)

    def home(self) -> str:
        if self.root:
            self._setup_root()
            if self.is_dir("/root"):
                return "/root"
        for line in self.run(["pwd"]).splitlines():
            if line.startswith("Remote working directory:"):
                return line.split(":", 1)[1].strip()
        return "/"

    def listdir(self, path: str) -> list:
        return parse_ls(self.run([f"ls -la {quote(path)}"]))

    def is_dir(self, path: str) -> bool:
        try:
            self.run([f"cd {quote(path)}"])
            return True
        except HostKeyError:
            raise
        except VmcError:
            return False

    def get(self, remote: str, local: str, recursive: bool = False) -> None:
        self.run([f"get {'-r ' if recursive else ''}{quote(remote)} {quote(plat.local_path(local))}"], timeout=3600)

    def put(self, local: str, remote: str, recursive: bool = False) -> None:
        self.run([f"put {'-r ' if recursive else ''}{quote(plat.local_path(local))} {quote(remote)}"], timeout=3600)

    def mkdir(self, path: str) -> None:
        self.run([f"mkdir {quote(path)}"])

    def rename(self, src: str, dst: str) -> None:
        self.run([f"rename {quote(src)} {quote(dst)}"])

    def copy(self, src: str, dst: str, recursive: bool = False) -> None:
        if not is_windows(self.contact.os):
            try:
                self.shell(["cp", "-a", "--", src, dst])
                return
            except VmcError as e:
                if "not found" not in str(e):
                    raise
        with tempfile.TemporaryDirectory(prefix="vmc-copy-") as tmp:
            local = os.path.join(tmp, "item")
            self.get(src, local, recursive)
            self.put(local, dst, recursive)

    def remove(self, path: str, is_dir: bool = False) -> None:
        if not is_dir:
            self.run([f"rm {quote(path)}"])
            return
        if not is_windows(self.contact.os) and posixpath.normpath(path) != "/":
            try:
                self.shell(["rm", "-rf", "--", path])
                return
            except VmcError as e:
                if "not found" not in str(e):
                    raise
        cmds: list = []

        def walk(d):
            for e in self.listdir(d):
                child = posixpath.join(d, e.name)
                if e.is_dir:
                    walk(child)
                else:
                    cmds.append(f"rm {quote(child)}")
            cmds.append(f"rmdir {quote(d)}")

        walk(path)
        self.run(cmds, timeout=1800)
