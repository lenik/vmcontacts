# Copyright (C) 2026 Lenik <vmcontacts@bodz.net>
# SPDX-License-Identifier: AGPL-3.0-or-later

from __future__ import annotations

import functools
import os
import shlex
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from typing import Callable, Optional
from urllib.parse import urlsplit, urlunsplit

from .. import plat
from .. import validate as V
from .. import vncauth
from ..i18n import N_, _
from ..model import Endpoint, Option, VmcError

REGISTRY: dict = {}

# Flags that make each terminal run the rest of the command line in the foreground.
TERMINAL_FLAGS = {
    "kitty": [],
    "foot": [],
    "ghostty": ["-e"],
    "alacritty": ["-e"],
    "wezterm": ["start", "--always-new-process", "--"],
    "terminator": ["-u", "-x"],
    "gnome-terminal": ["--wait", "--"],
    "mate-terminal": ["--disable-factory", "-x"],
    "xfce4-terminal": ["--disable-server", "-x"],
    "konsole": ["--nofork", "-e"],
    "tilix": ["--new-process", "-e"],
    "lxterminal": ["--no-remote", "-e"],
    "qterminal": ["-e"],
    "urxvt": ["-e"],
    "st": ["-e"],
    "xterm": ["-e"],
    "xdg-terminal-exec": [],
    "x-terminal-emulator": ["-e"],
}
TERMINALS = [(n, f) for n, f in TERMINAL_FLAGS.items() if n not in ("x-terminal-emulator", "xdg-terminal-exec")]
TERMINALS.insert(0, ("x-terminal-emulator", ["-e"]))
# Sentinels for the platform's own terminal handling.
CONSOLE = "vmcontacts:console"
MAC_TERMINAL = "vmcontacts:terminal.app"


@dataclass
class Launch:
    argv: list
    env: dict = field(default_factory=dict)
    stdin: Optional[bytes] = None
    cleanup: list = field(default_factory=list)
    terminal: bool = False

    def temp_file(self, data: bytes, suffix: str = "") -> str:
        fd, path = tempfile.mkstemp(prefix="vmc-", suffix=suffix)
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        self.cleanup.append(lambda: os.path.exists(path) and os.unlink(path))
        return path


@dataclass
class Context:
    endpoint: Endpoint
    host: str
    port: int
    settings: dict
    secret: Optional[str] = None
    askpass: Optional[Callable] = None
    ssh_opts: list = field(default_factory=list)
    title: str = ""
    original_host: str = ""


def register(cls):
    REGISTRY[cls.id] = cls()
    return cls


def get(pid: str) -> "Protocol":
    try:
        return REGISTRY[pid]
    except KeyError:
        raise VmcError(_("Unknown protocol: {name}").format(name=pid))


def opt(e: Endpoint, key: str, default=""):
    v = e.options.get(key, default)
    return default if v is None else v


def extra_args(e: Endpoint) -> list:
    raw = opt(e, "extra")
    try:
        return plat.split_args(raw) if raw else []
    except ValueError as err:
        raise VmcError(_("Invalid extra arguments: {error}").format(error=err))


def _gsettings(schema: str, key: str) -> str:
    if not shutil.which("gsettings"):
        return ""
    try:
        r = subprocess.run(["gsettings", "get", schema, key], stdin=subprocess.DEVNULL,
                           capture_output=True, timeout=2)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return r.stdout.decode(errors="replace").strip().strip("'") if r.returncode == 0 else ""


def desktop_terminal() -> str:
    """The terminal emulator the user or desktop environment prefers."""
    env = (os.environ.get("TERMINAL") or "").strip()
    if env and shutil.which(env):
        return env
    desktop = (os.environ.get("XDG_CURRENT_DESKTOP") or os.environ.get("DESKTOP_SESSION") or "").lower()
    schemas = []
    if "mate" in desktop:
        schemas.append(("org.mate.applications-terminal", "exec"))
    if "cinnamon" in desktop:
        schemas.append(("org.cinnamon.desktop.default-applications.terminal", "exec"))
    if "gnome" in desktop or "unity" in desktop:
        schemas.append(("org.gnome.desktop.default-applications.terminal", "exec"))
    for schema, key in schemas:
        exe = _gsettings(schema, key)
        if exe and shutil.which(exe):
            return exe
    if "kde" in desktop or "plasma" in desktop:
        for tool in ("kreadconfig6", "kreadconfig5"):
            if shutil.which(tool):
                try:
                    r = subprocess.run([tool, "--file", "kdeglobals", "--group", "General",
                                        "--key", "TerminalApplication"], stdin=subprocess.DEVNULL,
                                       capture_output=True, timeout=2)
                    exe = r.stdout.decode(errors="replace").strip()
                    if exe and shutil.which(exe):
                        return exe
                except (OSError, subprocess.TimeoutExpired):
                    pass
                break
    return ""


def terminal_command(exe: str) -> list:
    name = plat.exe_name(exe)
    if name == "x-terminal-emulator":
        real = os.path.basename(os.path.realpath(shutil.which(exe) or exe))
        if real in TERMINAL_FLAGS:
            name = real
    return [exe] + TERMINAL_FLAGS.get(name, ["-e"])


def terminal_prefix(settings: dict) -> list:
    custom = (settings.get("terminal") or "").strip()
    if custom:
        argv = plat.split_args(custom)
        if not shutil.which(argv[0]):
            raise VmcError(_("Client not found: {name}").format(name=argv[0]))
        if len(argv) == 1:
            return terminal_command(argv[0])
        return argv
    if plat.WINDOWS:
        return [CONSOLE]
    if plat.MACOS:
        env = (os.environ.get("TERMINAL") or "").strip()
        return terminal_command(env) if env and shutil.which(env) else [MAC_TERMINAL]
    preferred = desktop_terminal()
    if preferred:
        return terminal_command(preferred)
    for exe, _flags in TERMINALS:
        if shutil.which(exe):
            return terminal_command(exe)
    raise VmcError(_("No terminal emulator found. Set one in Settings."))


def mac_terminal(argv: list, launch: "Launch", title: str) -> list:
    """Open argv in Terminal.app and wait until it exits."""
    d = tempfile.mkdtemp(prefix="vmc-term-")
    script, done = os.path.join(d, "session.command"), os.path.join(d, "done")
    lines = ["#!/bin/sh", f"trap 'echo $? > {done}' EXIT"]
    lines += [f"export {k}={shlex.quote(v)}" for k, v in launch.env.items()]
    lines.append(f"printf '\\033]0;%s\\007' {shlex.quote(title)}")
    lines.append(shlex.join(argv))
    with open(script, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    os.chmod(script, 0o700)
    launch.cleanup.append(lambda: shutil.rmtree(d, ignore_errors=True))
    wait = (f'open -a Terminal {shlex.quote(script)} || exit 1; '
            f'while [ -d {shlex.quote(d)} ] && [ ! -s {shlex.quote(done)} ]; do sleep 0.5; done; '
            f'exit $(cat {shlex.quote(done)} 2>/dev/null || echo 0)')
    return ["/bin/sh", "-c", wait]


class Protocol:
    id = ""
    label = ""
    default_port = 0
    clients: tuple = ()
    options: tuple = ()
    needs_host = True
    forward = True  # uses a local forwarder when routed
    banner = b""

    def client(self, settings: dict) -> str:
        override = (settings.get("clients") or {}).get(self.id)
        if override:
            if shutil.which(override):
                return override
            raise VmcError(_("Client not found: {name}").format(name=override))
        for c in self.clients:
            if shutil.which(c):
                return c
        raise VmcError(_("Client not found: {name}").format(name=" / ".join(self.clients)))

    def available(self, settings: dict) -> bool:
        try:
            self.client(settings)
            return True
        except VmcError:
            return False

    def target(self, e: Endpoint):
        return V.host(e.host), V.port(e.port, self.default_port)

    def describe(self, e: Endpoint) -> str:
        u = f"{e.user}@" if e.user else ""
        p = f":{e.port}" if e.port and e.port != self.default_port else ""
        return f"{self.id}://{u}{e.host}{p}"

    def build(self, ctx: Context) -> Launch:
        raise NotImplementedError


EXTRA = Option("extra", N_("Extra arguments"))


def ssh_base(ctx: Context, exe: str = "ssh") -> Launch:
    e = ctx.endpoint
    argv = [exe, "-p" if exe == "ssh" else "-P", str(ctx.port)]
    u = V.user(e.user)
    if u:
        argv += ["-o", f"User={u}"]
    ident = opt(e, "identity")
    if ident:
        argv += ["-i", os.path.expanduser(ident)]
    if opt(e, "agent", False):
        argv += ["-A"]
    if exe == "ssh" and opt(e, "x11", False):
        argv += ["-X"]
    argv += ctx.ssh_opts
    argv += extra_args(e)
    launch = Launch(argv)
    if ctx.secret and ctx.askpass:
        launch.env.update(ctx.askpass(e.credential))
    return launch


@functools.lru_cache(maxsize=256)
def ssh_config_port(host: str) -> int:
    """Port configured for host in the user's SSH config."""
    if not shutil.which("ssh"):
        return 22
    try:
        r = subprocess.run(["ssh", "-G", "--", host], stdin=subprocess.DEVNULL, capture_output=True, timeout=3)
    except (OSError, subprocess.TimeoutExpired):
        return 22
    for line in r.stdout.decode(errors="replace").splitlines():
        if line.startswith("port "):
            try:
                return int(line.split()[1])
            except ValueError:
                break
    return 22


@functools.lru_cache(maxsize=256)
def ssh_config_hostname(host: str) -> str:
    """Address SSH would dial directly, or "" when the SSH config proxies it."""
    if not shutil.which("ssh"):
        return host
    try:
        r = subprocess.run(["ssh", "-G", "--", host], stdin=subprocess.DEVNULL, capture_output=True, timeout=3)
    except (OSError, subprocess.TimeoutExpired):
        return host
    name = host
    for line in r.stdout.decode(errors="replace").splitlines():
        key, _s, val = line.partition(" ")
        if key in ("proxyjump", "proxycommand") and val and val != "none":
            return ""
        if key == "hostname" and val:
            name = val
    return name


SSH_OPTIONS = (
    Option("identity", N_("Identity file")),
    Option("agent", N_("SSH agent"), "bool", False, hint=N_("Forward agent")),
    Option("x11", N_("X11"), "bool", False, hint=N_("Forward X11")),
    Option("command", N_("Remote command")),
    EXTRA,
)


@register
class SSH(Protocol):
    id = "ssh"
    label = "SSH"
    default_port = 22
    clients = ("ssh",)
    options = SSH_OPTIONS
    forward = False
    banner = b"SSH-"

    def target(self, e):
        h = V.host(e.host)
        return h, V.port(e.port) if e.port else ssh_config_port(h)

    def build(self, ctx):
        launch = ssh_base(ctx)
        launch.argv[0] = self.client(ctx.settings)
        cmd = opt(ctx.endpoint, "command")
        if opt(ctx.endpoint, "sudo", False):
            cmd = f"sudo -i -- sh -c {shlex.quote(cmd)}" if cmd else \
                "if command -v sudo >/dev/null 2>&1; then exec sudo -i; else exec doas -s; fi"
        if cmd:
            launch.argv += ["-t", "--", ctx.host, cmd]
        else:
            launch.argv += ["--", ctx.host]
        launch.terminal = True
        return launch


@register
class RDP(Protocol):
    id = "rdp"
    label = "RDP"
    default_port = 3389
    clients = ("xfreerdp3", "xfreerdp", "sdl-freerdp3", "sdl-freerdp", "wfreerdp", "rdesktop", "mstsc") + \
        (("open",) if plat.MACOS and any(os.path.isdir(f"/Applications/{a}.app") for a in
                                         ("Windows App", "Microsoft Remote Desktop", "Royal TSX", "Jump Desktop")) else ())
    options = (
        Option("domain", N_("Domain")),
        Option("size", N_("Resolution")),
        Option("fullscreen", N_("Full screen"), "bool", False),
        Option("ignore_cert", N_("Certificates"), "bool", False, hint=N_("Ignore certificate errors")),
        Option("alt_host", N_("Alternate host")),
        EXTRA,
    )

    def build(self, ctx):
        e = ctx.endpoint
        exe = self.client(ctx.settings)
        u = V.user(e.user)
        domain = V.user(opt(e, "domain"))
        size = opt(e, "size")
        if size and not all(p.isdigit() for p in size.lower().split("x")):
            raise VmcError(_("Invalid resolution: {value}").format(value=size))
        name = plat.exe_name(exe)
        if name in ("mstsc", "open"):
            return self._rdp_file(ctx, exe, name, u, domain, size)
        if "rdesktop" in name:
            argv = [exe]
            if u:
                argv += ["-u", u]
            if domain:
                argv += ["-d", domain]
            if size:
                argv += ["-g", size]
            if opt(e, "fullscreen", False):
                argv += ["-f"]
            argv += ["-T", ctx.title or ctx.original_host]
            launch = Launch(argv)
            if ctx.secret:
                argv += ["-p", "-"]
                launch.stdin = (ctx.secret + "\n").encode()
            argv += extra_args(e) + [V.hostport(ctx.host, ctx.port)]
            return launch
        argv = [exe, f"/v:{V.hostport(ctx.host, ctx.port)}", f"/t:{ctx.title or ctx.original_host}"]
        if u:
            argv.append(f"/u:{u}")
        if domain:
            argv.append(f"/d:{domain}")
        if size:
            argv.append(f"/size:{size}")
        if opt(e, "fullscreen", False):
            argv.append("/f")
        if opt(e, "ignore_cert", False):
            argv.append("/cert:ignore")
        elif "3" in name or name == "sdl-freerdp":
            # stdin carries the password, so FreeRDP cannot ask about certificates.
            argv.append("/cert:tofu")
        else:
            argv.append("/cert-tofu")
        launch = Launch(argv + extra_args(e))
        if ctx.secret:
            launch.argv.append("/from-stdin:force")
            launch.stdin = (ctx.secret + "\n").encode()
        return launch

    def _rdp_file(self, ctx, exe, name, u, domain, size):
        e = ctx.endpoint
        addr = V.hostport(ctx.host, ctx.port)
        rows = [f"full address:s:{addr}", "prompt for credentials:i:1",
                f"screen mode id:i:{2 if opt(e, 'fullscreen', False) else 1}"]
        if u:
            rows.append(f"username:s:{domain + chr(92) + u if domain else u}")
        if size:
            w, _x, h = size.lower().partition("x")
            rows += [f"desktopwidth:i:{w}", f"desktopheight:i:{h}"]
        launch = Launch([exe])
        path = launch.temp_file(("\r\n".join(rows) + "\r\n").encode("utf-16"), ".rdp")
        if name == "mstsc":
            if ctx.secret and u:
                target = f"TERMSRV/{ctx.host}"
                subprocess.run(["cmdkey", f"/generic:{target}", f"/user:{domain + chr(92) + u if domain else u}",
                                f"/pass:{ctx.secret}"], stdin=subprocess.DEVNULL, capture_output=True, timeout=10)
                launch.cleanup.append(lambda: subprocess.run(["cmdkey", f"/delete:{target}"],
                                                             stdin=subprocess.DEVNULL, capture_output=True, timeout=10))
                os.unlink(path)
                rows[1] = "prompt for credentials:i:0"
                path = launch.temp_file(("\r\n".join(rows) + "\r\n").encode("utf-16"), ".rdp")
            launch.argv += [path] + extra_args(e)
        else:
            launch.argv += ["-W", "-n", path]
        return launch


def vnc_passwd(secret: str) -> bytes:
    return vncauth.obfuscate(secret)


VNC_OPTIONS = (
    Option("fullscreen", N_("Full screen"), "bool", False),
    Option("viewonly", N_("View only"), "bool", False),
    Option("shared", N_("Shared"), "bool", True),
    EXTRA,
)


@register
class VNC(Protocol):
    id = "vnc"
    label = "VNC"
    default_port = 5900
    clients = ("vncviewer", "xtigervncviewer", "xvnc4viewer", "remmina", "tvnviewer") + \
        (("open",) if plat.MACOS else ())
    options = VNC_OPTIONS
    banner = b"RFB "

    def build(self, ctx):
        e = ctx.endpoint
        exe = self.client(ctx.settings)
        name = plat.exe_name(exe)
        if name == "remmina":
            return Launch([exe, "-c", f"vnc://{V.hostport(ctx.host, ctx.port)}"])
        if name == "open":
            from urllib.parse import quote

            cred = f"{quote(V.user(e.user), safe='')}:{quote(ctx.secret, safe='')}@" if ctx.secret else ""
            return Launch([exe, f"vnc://{cred}{V.hostport(ctx.host, ctx.port)}"])
        if name == "tvnviewer":
            argv = [exe, f"-host={ctx.host}", f"-port={ctx.port}"]
            if ctx.secret:
                argv.append(f"-password={ctx.secret}")
            if opt(e, "viewonly", False):
                argv.append("-viewonly=yes")
            if opt(e, "fullscreen", False):
                argv.append("-fullscreen=yes")
            return Launch(argv + extra_args(e))
        argv = [exe]
        if opt(e, "fullscreen", False):
            argv.append("-FullScreen")
        if opt(e, "viewonly", False):
            argv.append("-ViewOnly")
        if opt(e, "shared", True):
            argv.append("-Shared")
        launch = Launch(argv)
        if ctx.secret:
            blob = vnc_passwd(ctx.secret)
            if blob:
                argv += ["-passwd", launch.temp_file(blob)]
        argv += extra_args(e) + [f"{ctx.host}::{ctx.port}"]
        return launch


@register
class TigerVNC(VNC):
    id = "tigervnc"
    label = "TigerVNC"
    clients = ("xtigervncviewer", "vncviewer") + (("tvnviewer",) if plat.WINDOWS else ()) + \
        (("open",) if plat.MACOS else ())
    options = VNC_OPTIONS[:3] + (
        Option("quality", N_("Quality"), "choice", "auto", ("auto", "high", "medium", "low")),
        Option("security", N_("Security types")),
        EXTRA,
    )

    def build(self, ctx):
        launch = super().build(ctx)
        e = ctx.endpoint
        if plat.exe_name(launch.argv[0]) in ("open", "tvnviewer"):
            return launch
        extra = []
        q = opt(e, "quality", "auto")
        levels = {"high": 9, "medium": 6, "low": 2}
        if q in levels:
            extra += ["-AutoSelect=0", f"-QualityLevel={levels[q]}"]
        sec = opt(e, "security")
        if sec:
            if not all(ch.isalnum() or ch == "," for ch in sec):
                raise VmcError(_("Invalid security types: {value}").format(value=sec))
            extra.append(f"-SecurityTypes={sec}")
        launch.argv[-1:-1] = extra
        return launch


@register
class SPICE(Protocol):
    id = "spice"
    label = "SPICE"
    default_port = 5900
    clients = ("remote-viewer", "spicy")
    options = (Option("fullscreen", N_("Full screen"), "bool", False), EXTRA)
    banner = b""

    def build(self, ctx):
        exe = self.client(ctx.settings)
        e = ctx.endpoint
        if plat.exe_name(exe) == "spicy":
            return Launch([exe, "-h", ctx.host, "-p", str(ctx.port)] + extra_args(e))
        argv = [exe, f"--title={ctx.title or ctx.original_host}"]
        if opt(e, "fullscreen", False):
            argv.append("--full-screen")
        return Launch(argv + extra_args(e) + [f"spice://{V.hostport(ctx.host, ctx.port)}"])


@register
class DockerExec(Protocol):
    id = "docker"
    label = "Docker exec"
    default_port = 22
    clients = ("ssh", "docker")
    options = (
        Option("container", N_("Container")),
        Option("shell", N_("Shell"), "str", "/bin/sh"),
        Option("exec_user", N_("Container user")),
        Option("identity", N_("Identity file")),
    )
    forward = False

    def target(self, e):
        if not e.host:
            return "", 0
        h = V.host(e.host)
        return h, V.port(e.port) if e.port else ssh_config_port(h)

    def describe(self, e):
        return f"docker://{e.host or 'localhost'}/{opt(e, 'container')}"

    def build(self, ctx):
        e = ctx.endpoint
        cmd = ["docker", "exec", "-it"]
        eu = V.user(opt(e, "exec_user"))
        if eu:
            cmd += ["-u", eu]
        shell = opt(e, "shell") or "/bin/sh"
        V.name(shell.lstrip("/"))
        cmd += [V.name(opt(e, "container")), shell]
        if not ctx.host:
            if not shutil.which("docker"):
                raise VmcError(_("Client not found: {name}").format(name="docker"))
            return Launch(cmd, terminal=True)
        exe = shutil.which("ssh")
        if not exe:
            raise VmcError(_("Client not found: {name}").format(name="ssh"))
        launch = ssh_base(ctx)
        launch.argv += ["-t", "--", ctx.host, shlex.join(cmd)]
        launch.terminal = True
        return launch


@register
class Web(Protocol):
    id = "web"
    label = "Web console"
    default_port = 443
    clients = ("explorer",) if plat.WINDOWS else ("open",) if plat.MACOS else ("xdg-open", "open")
    options = (Option("url", N_("URL")),)

    def _url(self, e):
        u = opt(e, "url")
        if not u:
            h = V.host(e.host)
            u = f"https://{V.hostport(h, V.port(e.port, 443))}/"
        return V.url(u)

    def target(self, e):
        parts = urlsplit(self._url(e))
        return V.host(parts.hostname), V.port(parts.port, 443 if parts.scheme == "https" else 80)

    def describe(self, e):
        return opt(e, "url") or f"https://{e.host}"

    def build(self, ctx):
        u = self._url(ctx.endpoint)
        if (ctx.host, ctx.port) != self.target(ctx.endpoint):
            parts = urlsplit(u)
            u = urlunsplit(parts._replace(netloc=V.hostport(ctx.host, ctx.port)))
        exe = self.client(ctx.settings)
        if plat.WINDOWS and plat.exe_name(exe) == "explorer":
            return Launch(["rundll32", "url.dll,FileProtocolHandler", u])
        return Launch([exe, u])


@register
class Custom(Protocol):
    id = "custom"
    label = "Custom command"
    default_port = 0
    options = (
        Option("command", N_("Command ({host}, {port}, {user})")),
        Option("terminal", N_("Terminal"), "bool", False, hint=N_("Run in terminal")),
    )

    def client(self, settings):
        return ""

    def target(self, e):
        if not e.host:
            return "", 0
        return V.host(e.host), int(e.port or 0)

    def build(self, ctx):
        e = ctx.endpoint
        try:
            parts = plat.split_args(opt(e, "command"))
        except ValueError as err:
            raise VmcError(_("Invalid command: {error}").format(error=err))
        if not parts:
            raise VmcError(_("No command configured."))
        vals = {"host": ctx.host, "port": str(ctx.port), "user": V.user(e.user)}
        argv = []
        for p in parts:
            for k, v in vals.items():
                p = p.replace("{" + k + "}", v)
            argv.append(p)
        if not shutil.which(argv[0]):
            raise VmcError(_("Client not found: {name}").format(name=argv[0]))
        return Launch(argv, terminal=bool(opt(e, "terminal", False)))


def default_for_os(os_name: str) -> str:
    from ..distro import family, is_windows
    if is_windows(os_name):
        return "rdp"
    return {"macos": "vnc", "container": "docker"}.get(family(os_name) if os_name else os_name, "ssh")
