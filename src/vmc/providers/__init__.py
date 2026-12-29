# Copyright (C) 2026 Lenik <vmcontacts@bodz.net>
# SPDX-License-Identifier: AGPL-3.0-or-later

from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import dataclass, field

from ..i18n import _
from ..model import OFFLINE, ONLINE, STOPPED, UNKNOWN, ProviderAccount, VmcError

REGISTRY: dict = {}


@dataclass
class Machine:
    external_id: str
    name: str
    os: str = "linux"
    state: str = UNKNOWN
    public: str = ""
    private: str = ""
    user: str = ""
    protocol: str = ""
    port: int = 0
    options: dict = field(default_factory=dict)
    metadata: dict = field(default_factory=dict)
    tags: list = field(default_factory=list)
    description: str = ""
    template: bool = False
    route: str = ""
    credential: str = ""
    group: str = ""
    extra: list = field(default_factory=list)
    # Direct host-side port mapping: {"host", "route", "ports": {guest_port: host_port}}.
    portmap: dict = field(default_factory=dict)
    salt: str = ""
    hostname: str = ""

    def address(self, pref: str) -> str:
        if self.hostname and pref != "private":
            return self.hostname
        if pref == "public":
            return self.public or self.private
        if pref == "private":
            return self.private or self.public
        return self.public or self.private


def uniq_ips(*groups) -> list:
    out = []
    for group in groups:
        if group in (None, ""):
            continue
        items = [group] if isinstance(group, str) else group
        for item in items:
            ip = str(item or "").strip().split("/")[0]
            if ip and ip not in out:
                out.append(ip)
    return out


def ip_metadata(publics, privates) -> dict:
    publics, privates = uniq_ips(publics), uniq_ips(privates)
    meta = {}
    if publics:
        meta["public_ip"] = publics[0]
        if len(publics) > 1:
            meta["public_ips"] = ",".join(publics)
    if privates:
        meta["private_ip"] = privates[0]
        if len(privates) > 1:
            meta["private_ips"] = ",".join(privates)
    all_ips = uniq_ips(publics, privates)
    if all_ips:
        meta["ips"] = ",".join(all_ips)
    return meta


def guess_os(*hints) -> str:
    from ..distro import identify
    return identify(*hints)


def norm_state(value: str) -> str:
    v = (value or "").lower()
    if v in ("running", "active", "up", "online"):
        return ONLINE
    if v in ("stopped", "shutoff", "exited", "created", "paused", "suspended", "shelved_offloaded", "shelved"):
        return STOPPED
    if v in ("terminated", "error", "dead", "crashed"):
        return OFFLINE
    return UNKNOWN


def run_json(argv: list, timeout: float = 60):
    if not shutil.which(argv[0]):
        raise VmcError(_("Client not found: {name}").format(name=argv[0]))
    try:
        r = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise VmcError(_("{name} timed out.").format(name=argv[0]))
    except OSError as e:
        raise VmcError(str(e))
    if r.returncode != 0:
        msg = (r.stderr or r.stdout).decode(errors="replace").strip()
        raise VmcError(msg or f"{argv[0]} exited {r.returncode}")
    out = r.stdout.decode(errors="replace").strip()
    if not out:
        return {}
    try:
        return json.loads(out)
    except ValueError:
        raise VmcError(_("Unexpected output from {name}.").format(name=argv[0]))


class Provider:
    id = ""
    label = ""
    options: tuple = ()
    secret_label = ""
    actions: tuple = ()

    def __init__(self, account: ProviderAccount, app) -> None:
        self.account = account
        self.app = app

    def opt(self, key: str, default=""):
        v = self.account.options.get(key)
        return default if v in (None, "") else v

    def secret(self):
        return self.app.vault.get(self.account.credential) if self.account.credential else None

    def discover(self) -> list:
        raise NotImplementedError

    def status(self) -> dict:
        return {m.external_id: m.state for m in self.discover()}

    def power(self, external_id: str, action: str) -> None:
        raise VmcError(_("This provider does not support power control."))


def register(cls):
    REGISTRY[cls.id] = cls
    return cls


def get(kind: str):
    try:
        return REGISTRY[kind]
    except KeyError:
        raise VmcError(_("Unknown provider: {name}").format(name=kind))


def create(account: ProviderAccount, app) -> Provider:
    return get(account.kind)(account, app)


from . import aws, aliyun, docker, gcp, proxmox, openstack, wireguard  # noqa: E402,F401
