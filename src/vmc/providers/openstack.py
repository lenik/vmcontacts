# Copyright (C) 2026 Lenik <vmcontacts@bodz.net>
# SPDX-License-Identifier: AGPL-3.0-or-later

from __future__ import annotations

import ipaddress
import re

from ..i18n import N_
from ..model import Option
from . import Machine, Provider, guess_os, norm_state, register, run_json


def split_addresses(networks) -> tuple:
    if isinstance(networks, dict):
        ips = [ip for v in networks.values() for ip in (v if isinstance(v, list) else [v])]
    else:
        ips = re.findall(r"\d+\.\d+\.\d+\.\d+", str(networks or ""))
    public = private = ""
    for ip in ips:
        try:
            addr = ipaddress.ip_address(ip)
        except ValueError:
            continue
        if addr.version != 4:
            continue
        if addr.is_private:
            private = private or ip
        else:
            public = public or ip
    return public, private


def _name(v) -> str:
    if isinstance(v, dict):
        return str(v.get("name") or v.get("original_name") or v.get("id") or "")
    return str(v or "")


def parse(rows: list) -> list:
    out = []
    for r in rows:
        sid = r["ID"]
        public, private = split_addresses(r.get("Networks"))
        image = _name(r.get("Image Name") or r.get("Image"))
        tags = r.get("Tags") or []
        if isinstance(tags, str):
            tags = [t.strip() for t in tags.split(",") if t.strip()]
        out.append(Machine(
            external_id=sid,
            name=r.get("Name") or sid,
            os=guess_os(image),
            state=norm_state(r.get("Status", "")),
            public=public,
            private=private,
            tags=list(tags),
            metadata={"server_id": sid, "flavor": _name(r.get("Flavor")), "image": image,
                      "zone": str(r.get("Availability Zone") or ""),
                      "private_ip": private, "public_ip": public},
        ))
    return out


@register
class OpenStack(Provider):
    id = "openstack"
    label = "OpenStack"
    options = (
        Option("cloud", N_("Cloud name")),
        Option("region", N_("Region")),
        Option("user", N_("Default user")),
    )
    actions = ("start", "stop", "reboot")

    def _argv(self, *args) -> list:
        argv = ["openstack"]
        if self.opt("cloud"):
            argv += ["--os-cloud", self.opt("cloud")]
        if self.opt("region"):
            argv += ["--os-region-name", self.opt("region")]
        return argv + list(args)

    def discover(self):
        ms = parse(run_json(self._argv("server", "list", "--long", "-f", "json")))
        for m in ms:
            m.user = self.opt("user")
        return ms

    def power(self, external_id, action):
        run_json(self._argv("server", action, external_id), timeout=120)
