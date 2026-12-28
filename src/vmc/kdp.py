# Copyright (C) 2026 Lenik <vmcontacts@bodz.net>
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Default passwords derived on demand with kdp."""

from __future__ import annotations

import functools
import os
import re
import shutil
import subprocess

from .i18n import _
from .model import VmcError

PREFIX = "kdp:"
SECRET_SETTINGS = ("kdp_passphrase", "kdp_master")
# Protocols that log in with the derived password.
PROTOCOLS = ("rdp", "vnc", "tigervnc")


def is_ref(ref: str) -> bool:
    return bool(ref) and ref.startswith(PREFIX)


def ref(salt: str) -> str:
    return PREFIX + salt


def enabled(settings: dict) -> bool:
    return bool(settings.get("kdp_enabled"))


def docker_salt(image: str) -> str:
    image = (image or "").strip()
    if image.startswith("sha256:"):
        return image[7:19]
    return image


def salt_for(store, c) -> str:
    """The kdp salt of a contact: the Proxmox VM ID or the Docker image name."""
    salt = c.metadata.get("kdp_salt", "")
    if salt:
        return salt
    acc = store.accounts.get(c.provider)
    kind = acc.kind if acc else ""
    if kind == "proxmox":
        return c.metadata.get("vmid", "")
    if kind in ("aws", "aliyun", "gcp"):
        return c.metadata.get("instance_id", "") or c.external_id
    if kind == "docker":
        e = c.primary
        image = c.metadata.get("image") or (e.options.get("image") if e else "") or c.metadata.get("image_id", "")
        return docker_salt(image)
    return ""


@functools.lru_cache(maxsize=8)
def _supports_fd(exe: str) -> bool:
    """kdp 0.4 and later read secrets from file descriptors."""
    try:
        p = subprocess.run([exe, "--version"], stdin=subprocess.DEVNULL, capture_output=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return False
    m = re.match(rb"kdp (\d+)\.(\d+)", p.stdout)
    return bool(m) and (int(m.group(1)), int(m.group(2))) >= (0, 4)


def derive(salt: str, settings: dict, vault) -> str:
    if not salt:
        raise VmcError(_("No kdp salt is known for this contact."))
    exe = os.path.expanduser(settings.get("kdp_command") or "kdp")
    if not shutil.which(exe):
        raise VmcError(_("Client not found: {name}").format(name=exe))
    argv = [exe, "generate", "-c"]
    user = settings.get("kdp_user") or ""
    profile = settings.get("kdp_profile") or ""
    if user:
        argv += ["-u", user]
    if profile:
        argv += ["-p", profile]
    use_fd = os.name != "nt" and _supports_fd(exe)
    fds = []
    try:
        for key, flag, long in (("kdp_passphrase", "-P", "--passphrase-fd"),
                                ("kdp_master", "-Q", "--master-password-fd")):
            r = settings.get(key) or ""
            if r and not is_ref(r):
                val = vault.get(r)
                if val is None:
                    raise VmcError(_("The kdp passphrase is missing from the keyring."))
                if use_fd:
                    rd, wr = os.pipe()
                    fds.append(rd)
                    os.write(wr, (val + "\n").encode())
                    os.close(wr)
                    argv += [long, str(rd)]
                else:
                    argv += [flag, val]
        argv += ["--", salt]
        try:
            p = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, timeout=30,
                               **({"pass_fds": tuple(fds)} if fds else {}))
        except subprocess.TimeoutExpired:
            raise VmcError(_("{name} timed out.").format(name="kdp"))
        except OSError as e:
            raise VmcError(str(e))
    finally:
        for fd in fds:
            os.close(fd)
    out = p.stdout.decode(errors="replace").strip("\r\n")
    if p.returncode != 0 or not out:
        msg = p.stderr.decode(errors="replace").strip()
        raise VmcError(msg or _("kdp could not derive a password."))
    return out
