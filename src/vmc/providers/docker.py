# Copyright (C) 2026 Lenik <vmcontacts@bodz.net>
# SPDX-License-Identifier: AGPL-3.0-or-later

from __future__ import annotations

import json
import shutil
import subprocess

from .. import kdp
from .. import validate as V
from ..i18n import N_, _
from ..model import UNKNOWN, Option, VmcError
from . import Machine, Provider, norm_state, register


def json_lines(out: str) -> list:
    rows = []
    for line in out.splitlines():
        line = line.strip()
        if line.startswith("{"):
            rows.append(json.loads(line))
    return rows


@register
class Docker(Provider):
    id = "docker"
    label = "Docker"
    options = (
        Option("host", N_("Docker host contact"), "contact"),
        Option("images", N_("Images"), "bool", False, hint=N_("Include images")),
        Option("stopped", N_("Stopped"), "bool", True, hint=N_("Include stopped containers")),
        Option("sudo", N_("sudo"), "bool", False, hint=N_("Use sudo")),
        Option("shell", N_("Shell"), "str", "/bin/sh"),
    )
    actions = ("start", "stop", "reboot")

    def _host(self):
        cid = self.opt("host")
        if not cid:
            return None
        c = self.app.store.contacts.get(cid)
        if c is None:
            raise VmcError(_("The Docker host contact no longer exists."))
        return c

    def _run(self, *args) -> str:
        cmd = (["sudo", "-n"] if self.opt("sudo", False) else []) + ["docker", *args]
        host = self._host()
        if host is not None:
            return self.app.sessions.run_ssh(host, cmd, timeout=60)
        if not shutil.which("docker"):
            raise VmcError(_("Client not found: {name}").format(name="docker"))
        try:
            r = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, timeout=60)
        except subprocess.TimeoutExpired:
            raise VmcError(_("{name} timed out.").format(name="docker"))
        if r.returncode != 0:
            raise VmcError(r.stderr.decode(errors="replace").strip())
        return r.stdout.decode(errors="replace")

    def _base(self) -> dict:
        host = self._host()
        if host is None:
            return {"host": "", "port": 0, "user": "", "route": "direct", "credential": "", "identity": ""}
        e = self.app.store.resolve(host, host.endpoints[self.app.sessions.ssh_endpoint(host)])
        return {"host": e.host, "port": e.port, "user": e.user, "route": e.route or "direct",
                "credential": e.credential, "identity": e.options.get("identity", "")}

    def _machine(self, base, **kw) -> Machine:
        opts = {"shell": self.opt("shell", "/bin/sh")}
        if base["identity"]:
            opts["identity"] = base["identity"]
        opts.update(kw.pop("options", {}))
        return Machine(os="container", protocol="docker", private=base["host"], port=base["port"],
                       user=base["user"], route=base["route"], credential=base["credential"],
                       options=opts, **kw)

    def containers(self) -> list:
        args = ["ps", "--no-trunc", "--format", "{{json .}}"]
        if self.opt("stopped", True):
            args.insert(1, "-a")
        base = self._base()
        out = []
        for r in json_lines(self._run(*args)):
            name = r.get("Names", "").split(",")[0] or r["ID"][:12]
            out.append(self._machine(
                base, external_id=f"container:{name}", name=name, state=norm_state(r.get("State", "")),
                options={"container": name},
                salt=kdp.docker_salt(r.get("Image", "")),
                metadata={"container_id": r.get("ID", ""), "image": r.get("Image", ""),
                          "ports": r.get("Ports", ""), "status": r.get("Status", "")},
            ))
        return out

    def images(self) -> list:
        base = self._base()
        out, seen = [], set()
        for r in json_lines(self._run("images", "--format", "{{json .}}")):
            repo, tag = r.get("Repository", ""), r.get("Tag", "")
            ref = f"{repo}:{tag}" if repo and repo != "<none>" and tag != "<none>" else r.get("ID", "")
            if not ref or ref in seen:
                continue
            seen.add(ref)
            out.append(self._machine(
                base, external_id=f"image:{ref}", name=ref, state=UNKNOWN, template=True,
                options={"image": ref, "account": self.account.id},
                salt=kdp.docker_salt(ref),
                metadata={"image_id": r.get("ID", ""), "size": r.get("Size", "")},
            ))
        return out

    def discover(self):
        ms = self.containers()
        if self.opt("images", False):
            ms += self.images()
        return ms

    def status(self):
        return {m.external_id: m.state for m in self.containers()}

    def power(self, external_id, action):
        kind, _s, name = external_id.partition(":")
        if kind != "container":
            raise VmcError(_("Images cannot be powered on or off."))
        verb = {"start": "start", "stop": "stop", "reboot": "restart"}[action]
        self._run(verb, V.name(name))

    def start_image(self, image: str, name: str) -> str:
        args = ["run", "-d", "-it", "--name", V.name(name), V.name(image)]
        self._run(*args)
        return name
