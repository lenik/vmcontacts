# Copyright (C) 2026 Lenik <vmcontacts@bodz.net>
# SPDX-License-Identifier: AGPL-3.0-or-later

from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
from urllib import error, request
from urllib.parse import quote

from .. import protocols
from .. import validate as V
from ..i18n import N_, _
from ..model import STOPPED, Hop, Option, Route, VmcError
from . import Machine, Provider, guess_os, ip_metadata, local, norm_state, register, uniq_ips
from ..distro import is_windows

API = "https://compute.googleapis.com/compute/v1"
SCOPE = "https://www.googleapis.com/auth/compute"


def _tail(url) -> str:
    return str(url or "").rstrip("/").rsplit("/", 1)[-1]


def parse(instances: list, project: str = "") -> list:
    out = []
    for i in instances:
        iid = str(i["id"])
        name = i.get("name") or iid
        zone = _tail(i.get("zone"))
        nics = i.get("networkInterfaces") or []
        ips = uniq_ips(
            [a.get("natIP") for n in nics for a in n.get("accessConfigs") or []],
            [a.get("externalIpv6") for n in nics for a in n.get("ipv6AccessConfigs") or []],
            [n.get("ipv6Address") for n in nics],
        )
        privates = uniq_ips([n.get("networkIP") for n in nics])
        private = privates[0] if privates else ""
        licenses = [_tail(x) for d in i.get("disks") or [] for x in d.get("licenses") or []]
        sources = []
        for d in i.get("disks") or []:
            src = d.get("sourceImage") or (d.get("initializeParams") or {}).get("sourceImage") or ""
            if src:
                sources.append(_tail(src))
            if d.get("licenses"):
                sources += [_tail(x) for x in d.get("licenses") or []]
        image_name = sources[0] if sources else (licenses[0] if licenses else "")
        status = i.get("status", "")
        state = STOPPED if status.upper() in ("TERMINATED", "SUSPENDED") else norm_state(status)
        tags = [f"{k}={v}" if v else k for k, v in (i.get("labels") or {}).items() if not k.startswith("goog-")]
        tags += [t for t in (i.get("tags") or {}).get("items") or [] if t not in tags]
        out.append(Machine(
            external_id=iid,
            name=name,
            os=guess_os(image_name, *sources, *licenses, name),
            state=state,
            public=ips[0] if ips else "",
            private=private,
            description=i.get("description", ""),
            tags=tags,
            salt=iid,
            metadata={
                "instance_id": iid,
                "instance_name": name,
                "instance_type": _tail(i.get("machineType")),
                "project": project,
                "region": zone.rsplit("-", 1)[0] if zone else "",
                "zone": zone,
                "image": image_name,
                **ip_metadata(ips, privates),
            },
        ))
    return out


@register
class GCP(Provider):
    id = "gcp"
    label = "Google Cloud"
    options = (
        Option("project", N_("Project")),
        Option("zone", N_("Zone")),
        Option("credentials", N_("Service account key file")),
        Option("proxy", N_("Proxy")),
        Option("ssh_host", N_("SSH host for gcloud")),
        Option("vnc", N_("TigerVNC connection"), "bool", False, hint=N_("Add through SSH")),
        Option("user", N_("Default user")),
    )
    actions = ("start", "stop", "reboot")

    def _project(self) -> str:
        return self.opt("project") or local.gcp_config()[0]

    def _proxy(self) -> str:
        return self.opt("proxy") or local.gcp_config()[2]

    def _rest(self, creds: str, project: str, path: str, method: str = "GET") -> dict:
        try:
            from google.auth.transport.requests import Request
            from google.oauth2 import service_account
        except ImportError:
            raise VmcError(_("google-auth is required when using a service account key file."))
        proxy = self._proxy()
        try:
            c = service_account.Credentials.from_service_account_file(os.path.expanduser(creds), scopes=[SCOPE])
            req = Request()
            if proxy:
                req.session.proxies.update({"http": proxy, "https": proxy})
            c.refresh(req)
        except Exception as e:
            raise VmcError(str(e))
        opener = request.build_opener(request.ProxyHandler({"http": proxy, "https": proxy} if proxy else {}))
        r = request.Request(f"{API}/projects/{quote(project)}/{path}", method=method,
                            data=b"" if method == "POST" else None,
                            headers={"Authorization": f"Bearer {c.token}"})
        try:
            with opener.open(r, timeout=60) as resp:
                return json.load(resp)
        except error.HTTPError as e:
            raise VmcError(f"Google Cloud API: HTTP {e.code}")
        except (OSError, ValueError) as e:
            raise VmcError(f"Google Cloud API: {getattr(e, 'reason', e)}")

    def _gcloud(self, args: list):
        project = self._project()
        argv = ["gcloud", "compute", "instances", *args, "--format=json", "--quiet"]
        if project:
            argv.append(f"--project={project}")
        remote = self.opt("ssh_host")
        env = dict(os.environ)
        if remote:
            _s, user, host, port = V.parse_target(remote)
            cmd = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=15"]
            if port:
                cmd += ["-p", str(port)]
            if user:
                cmd += ["-o", f"User={V.user(user)}"]
            argv = cmd + ["--", V.host(host), shlex.join(argv)]
        else:
            proxy = self._proxy()
            if proxy:
                env.update(https_proxy=proxy, http_proxy=proxy, HTTPS_PROXY=proxy, HTTP_PROXY=proxy)
        if not shutil.which(argv[0]):
            raise VmcError(_("Client not found: {name}").format(name=argv[0]))
        try:
            r = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, timeout=90, env=env)
        except subprocess.TimeoutExpired:
            raise VmcError(_("{name} timed out.").format(name="gcloud"))
        except OSError as e:
            raise VmcError(str(e))
        if r.returncode != 0:
            raise VmcError((r.stderr or r.stdout).decode(errors="replace").strip() or f"gcloud exited {r.returncode}")
        out = r.stdout.decode(errors="replace").strip()
        try:
            return json.loads(out) if out else []
        except ValueError:
            raise VmcError(_("Unexpected output from {name}.").format(name="gcloud"))

    def _creds(self) -> str:
        if self.opt("ssh_host"):
            return ""
        return self.opt("credentials") or local.gcp_config()[1]

    def _instances(self) -> list:
        creds = self._creds()
        if not creds:
            return self._gcloud(["list"])
        project = self._project()
        if not project:
            raise VmcError(_("No project is configured."))
        items, token = [], ""
        while True:
            path = "aggregated/instances" + (f"?pageToken={quote(token)}" if token else "")
            data = self._rest(creds, project, path)
            for scope in (data.get("items") or {}).values():
                items += scope.get("instances") or []
            token = data.get("nextPageToken", "")
            if not token:
                return items

    def _tunnel(self, m: Machine) -> str:
        host = m.address(self.account.address)
        user = m.user or self.app.store.settings().get("kdp_login") or ""
        hops = [Hop("ssh", host, protocols.ssh_config_port(host), user)]
        name = _("via {route}").format(route=m.name)
        store = self.app.store
        for r in store.routes.values():
            if r.name == name and r.hops == hops:
                return r.id
        return store.save("routes", Route(name=name, hops=hops)).id

    def discover(self):
        ms = parse(self._instances(), self._project())
        zones = self.opt("zone").replace(",", " ").split()
        if zones:
            ms = [m for m in ms if m.metadata["zone"] in zones or m.metadata["region"] in zones]
        for m in ms:
            m.user = self.opt("user")
        local.annotate("gcp", ms)
        if self.opt("vnc", False):
            for m in ms:
                if not is_windows(m.os) and m.address(self.account.address):
                    m.extra.append({"protocol": "tigervnc", "host": "127.0.0.1", "port": 5900, "user": m.user,
                                    "route": self._tunnel(m), "options": {"provider_extra": "vnc"},
                                    "label": "VNC"})
        return ms

    def power(self, external_id, action):
        c = self.app.store.find_external(self.account.id, external_id)
        name = c.metadata.get("instance_name", "") if c else ""
        zone = c.metadata.get("zone", "") if c else ""
        if not (name and zone):
            raise VmcError(_("No zone is known for this instance."))
        verb = {"start": "start", "stop": "stop", "reboot": "reset"}[action]
        creds = self._creds()
        if creds:
            project = c.metadata.get("project") or self._project()
            self._rest(creds, project, f"zones/{quote(zone)}/instances/{quote(name)}/{verb}", "POST")
            return
        self._gcloud([verb, name, f"--zone={zone}"])
