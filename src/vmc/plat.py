# Copyright (C) 2026 Lenik <vmcontacts@bodz.net>
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Differences between Linux, macOS and Windows."""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

WINDOWS = os.name == "nt"
MACOS = sys.platform == "darwin"
FROZEN = bool(getattr(sys, "frozen", False))

CREATE_NEW_CONSOLE = 0x00000010
CREATE_NO_WINDOW = 0x08000000


def bundle_dir() -> Path:
    """Directory holding the vmc package and bundled resources."""
    if FROZEN:
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    return Path(__file__).resolve().parents[1]


def data_home() -> Path:
    if os.environ.get("XDG_DATA_HOME"):
        return Path(os.environ["XDG_DATA_HOME"])
    if WINDOWS:
        return Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
    if MACOS:
        return Path.home() / "Library" / "Application Support"
    return Path.home() / ".local" / "share"


def config_home() -> Path:
    if os.environ.get("XDG_CONFIG_HOME"):
        return Path(os.environ["XDG_CONFIG_HOME"])
    if WINDOWS:
        return Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
    return Path.home() / ".config"


def hosts_file() -> str:
    if WINDOWS:
        return str(Path(os.environ.get("SystemRoot") or r"C:\Windows") / "System32" / "drivers" / "etc" / "hosts")
    return "/etc/hosts"


def exe_name(path: str) -> str:
    name = os.path.basename(path.replace("\\", "/"))
    if name.lower().endswith((".exe", ".cmd", ".bat")):
        name = name[:-4].lower()
    return name


def split_args(text: str) -> list:
    """Split a command line, keeping Windows backslashes intact."""
    if not WINDOWS:
        return shlex.split(text)
    parts = shlex.split(text, posix=False)
    return [p[1:-1] if len(p) >= 2 and p[0] == p[-1] and p[0] in "\"'" else p for p in parts]


def join_args(argv: list) -> str:
    return subprocess.list2cmdline(argv) if WINDOWS else shlex.join(argv)


def local_path(path: str) -> str:
    """Local path in the form OpenSSH's sftp accepts."""
    return path.replace("\\", "/") if WINDOWS else path


def ssh_path(path: str) -> str:
    p = local_path(str(path))
    return f'"{p}"' if " " in p else p


def extra_dirs() -> list:
    home = Path.home()
    if MACOS:
        dirs = ["/opt/homebrew/bin", "/usr/local/bin", "/opt/local/bin", str(home / ".local/bin"),
                "/Applications/Docker.app/Contents/Resources/bin",
                "/Applications/kitty.app/Contents/MacOS", "/Applications/WezTerm.app/Contents/MacOS",
                "/Applications/Alacritty.app/Contents/MacOS", "/Applications/Ghostty.app/Contents/MacOS"]
        for pattern in ("TigerVNC*/Contents/MacOS", "RealVNC*/Contents/MacOS"):
            dirs += [str(p) for p in Path("/Applications").glob(pattern)]
        return dirs
    if WINDOWS:
        pf = [os.environ.get(k) for k in ("ProgramFiles", "ProgramFiles(x86)", "ProgramW6432")]
        dirs = [str(Path(os.environ.get("SystemRoot") or r"C:\Windows") / "System32" / "OpenSSH")]
        for base in dict.fromkeys(p for p in pf if p):
            for sub in ("TigerVNC", "TightVNC", "UltraVNC", "RealVNC/VNC Viewer", "FreeRDP", "Docker/Docker/resources/bin",
                        "WireGuard", "AmneziaWG", "Amazon/AWSCLIV2", "Google/Cloud SDK/google-cloud-sdk/bin",
                        "VirtViewer/bin", "WezTerm", "Alacritty"):
                dirs.append(str(Path(base) / sub))
            dirs += [str(p) for p in Path(base).glob("VirtViewer*/bin")]
        local = os.environ.get("LOCALAPPDATA")
        if local:
            dirs += [str(Path(local) / "Microsoft/WindowsApps"),
                     str(Path(local) / "Google/Cloud SDK/google-cloud-sdk/bin")]
        dirs += [str(home / "scoop/shims"), str(home / ".local/bin")]
        return dirs
    return []


def _hide_consoles() -> None:
    """Keep helper processes from flashing console windows and resolve .cmd shims."""
    base = subprocess.Popen
    if getattr(base, "_vmc", False):
        return

    class Popen(base):
        _vmc = True

        def __init__(self, args, *a, **kw):
            if isinstance(args, (list, tuple)) and args and not kw.get("shell"):
                exe = os.fspath(args[0])
                if not os.path.dirname(exe):
                    found = shutil.which(exe)
                    if found:
                        args = [found, *args[1:]]
            flags = kw.get("creationflags", 0)
            if not flags & (CREATE_NEW_CONSOLE | CREATE_NO_WINDOW) and not _has_console():
                kw["creationflags"] = flags | CREATE_NO_WINDOW
            super().__init__(args, *a, **kw)

    subprocess.Popen = Popen


def _has_console() -> bool:
    import ctypes

    return bool(ctypes.windll.kernel32.GetConsoleWindow())


def setup() -> None:
    if WINDOWS or MACOS:
        path = [p for p in os.environ.get("PATH", "").split(os.pathsep) if p]
        seen = {os.path.normcase(p) for p in path}
        for d in extra_dirs():
            if os.path.isdir(d) and os.path.normcase(d) not in seen:
                path.append(d)
                seen.add(os.path.normcase(d))
        os.environ["PATH"] = os.pathsep.join(path)
    if WINDOWS:
        _hide_consoles()
        for stream in (sys.stdout, sys.stderr):
            if stream is not None and hasattr(stream, "reconfigure"):
                try:
                    stream.reconfigure(errors="replace")
                except (OSError, ValueError):
                    pass
    if FROZEN:
        if sys.stdout is None:
            sys.stdout = open(os.devnull, "w")
        if sys.stderr is None:
            sys.stderr = open(os.devnull, "w")
