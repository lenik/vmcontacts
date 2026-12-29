# Copyright (C) 2026 Lenik <vmcontacts@bodz.net>
# SPDX-License-Identifier: AGPL-3.0-or-later

from __future__ import annotations

import http.client
import json
import logging
import os
import re
import ssl
from concurrent.futures import ThreadPoolExecutor
from urllib import error, parse, request

from .. import protocols
from ..i18n import N_, _
from ..model import Hop, Option, Route, VmcError
from . import Machine, Provider, guess_os, ip_metadata, norm_state, register, uniq_ips

log = logging.getLogger(__name__)

# Guest port -> base of the host-side port; the VM ID is added to the base.
PORTMAP = {51820: 20000, 2049: 21000, 22: 22000, 3389: 23000, 443: 24000,
           5900: 25000, 8080: 26000, 8443: 27000, 80: 28000, 9000: 29000}


def portmap(vmid: int) -> dict:
    vmid = int(vmid)
    if not 0 <= vmid < 1000:
        return {}
    return {guest: base + vmid for guest, base in PORTMAP.items()}


class ApiUnavailable(VmcError):
    pass


_MAC = re.compile(r"((?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2})")

# Runs on the Proxmox host so a whole discovery costs one SSH round trip.
_COLLECT = r'''
import json, os, subprocess, sys
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import unquote

KEEP = ("ostype", "agent", "ciuser", "tags", "vga")

def pvesh(path, *args, timeout=10):
    r = subprocess.run(["pvesh", "get", path, *args, "--output-format", "json"],
                       capture_output=True, timeout=timeout)
    if r.returncode:
        raise RuntimeError(r.stderr.decode(errors="replace").strip() or "pvesh failed")
    return json.loads(r.stdout or b"null")

def config(node, kind, vmid):
    d = "qemu-server" if kind == "qemu" else "lxc"
    cfg, desc = {}, []
    try:
        with open(f"/etc/pve/nodes/{node}/{d}/{vmid}.conf", errors="replace") as f:
            for line in f:
                line = line.rstrip("\n")
                if line.startswith("["):
                    break
                if line.startswith("#"):
                    desc.append(unquote(line[1:]))
                    continue
                k, sep, v = line.partition(":")
                if sep and (k in KEEP or k.startswith("net") or k.startswith("ipconfig")):
                    cfg[k] = v.strip()
    except OSError:
        pass
    cfg["description"] = "\n".join(desc)
    return cfg

def agent_on(v):
    v = str(v or "0")
    first = v.split(",")[0]
    return first in ("1", "enabled=1")

res = pvesh("/cluster/resources", "--type", "vm", timeout=30) or []
neigh = {}
try:
    out = subprocess.run(["ip", "-4", "-j", "neigh"], capture_output=True, timeout=5).stdout
    for n in json.loads(out or b"[]"):
        if n.get("lladdr"):
            neigh.setdefault(n["lladdr"].lower(), n["dst"])
except Exception:
    pass

def one(r):
    kind, node, vmid = r["type"], r["node"], r["vmid"]
    cfg = config(node, kind, vmid)
    item = {"resource": r, "config": cfg}
    static = any("ip=" in v and "ip=dhcp" not in v for k, v in cfg.items()
                 if k.startswith("ipconfig") or (kind == "lxc" and k.startswith("net")))
    if r.get("status") == "running" and not static:
        base = f"/nodes/{node}/{kind}/{vmid}"
        try:
            if kind == "qemu" and agent_on(cfg.get("agent")):
                item["agent"] = pvesh(base + "/agent/network-get-interfaces", timeout=6)
            elif kind == "lxc":
                item["interfaces"] = pvesh(base + "/interfaces", timeout=6)
        except Exception:
            pass
    return item

with ThreadPoolExecutor(6) as pool:
    items = list(pool.map(one, res))
json.dump({"items": items, "neigh": neigh}, sys.stdout)
'''


def config_ips(cfg: dict) -> list:
    ips = []
    for key in sorted(cfg):
        if key.startswith("ipconfig") or key.startswith("net"):
            ips += re.findall(r"(?:^|,)ip=([0-9a-fA-F:.]+)", str(cfg[key]))
    return uniq_ips(ip for ip in ips if ip not in ("dhcp", "auto"))


def config_ip(cfg: dict) -> str:
    ips = config_ips(cfg)
    return ips[0] if ips else ""


def config_macs(cfg: dict) -> list:
    out = []
    for key in sorted(cfg):
        if re.fullmatch(r"net\d+", key):
            m = _MAC.search(str(cfg[key]))
            if m:
                out.append(m.group(1).lower())
    return out


def agent_enabled(cfg: dict) -> bool:
    first = str(cfg.get("agent", "0")).split(",")[0].strip()
    return first in ("1", "enabled=1")


def agent_ips(data, macs=()) -> list:
    nics = [n for n in (data or {}).get("result", []) if n.get("name") != "lo"]
    nics.sort(key=lambda n: (n.get("hardware-address") or "").lower() not in macs)
    ips = []
    for nic in nics:
        for a in nic.get("ip-addresses", []):
            ip = a.get("ip-address", "")
            kind = a.get("ip-address-type")
            if kind in ("ipv4", "ipv6") and ip and not ip.startswith(("127.", "169.254.", "::1", "fe80:")):
                ips.append(ip)
    return uniq_ips(ips)


def agent_ip(data, macs=()) -> str:
    ips = agent_ips(data, macs)
    return next((ip for ip in ips if ":" not in ip), ips[0] if ips else "")


def lxc_ips(data) -> list:
    ips = []
    for nic in data or []:
        if nic.get("name") == "lo":
            continue
        for key in ("inet", "inet6"):
            if nic.get(key):
                ips.append(str(nic[key]).split("/")[0])
    return uniq_ips(ips)


def lxc_ip(data) -> str:
    ips = lxc_ips(data)
    return next((ip for ip in ips if ":" not in ip), ips[0] if ips else "")


@register
class Proxmox(Provider):
    id = "proxmox"
    label = "Proxmox VE"
    options = (
        Option("url", N_("API URL"), "str", "https://localhost:8006"),
        Option("token_id", N_("API token ID")),
        Option("verify", N_("TLS certificate"), "bool", True, hint=N_("Verify TLS certificate")),
        Option("ca_file", N_("CA certificate file")),
        Option("host", N_("SSH host contact"), "contact"),
        Option("sudo", N_("sudo"), "bool", False, hint=N_("Use sudo")),
        Option("via_host", N_("SSH relayed"), "bool", True, hint=N_("Connect to guest through the SSH host")),
        Option("portmap", N_("Port mappings"), "bool", False, hint=N_("Connect through host port mapping")),
        Option("portmap_host", N_("Port mapping host")),
        Option("vnc", N_("TigerVNC connection"), "bool", False, hint=N_("Add for each guest")),
        Option("user", N_("Default user")),
    )
    secret_label = N_("API token secret")
    actions = ("start", "stop", "reboot")

    def __init__(self, account, app) -> None:
        super().__init__(account, app)
        self._ctx = None
        self._token = None
        self._api_down = False

    def _host(self):
        cid = self.opt("host")
        if not cid:
            return None
        c = self.app.store.contacts.get(cid)
        if c is None:
            raise VmcError(_("The SSH host contact no longer exists."))
        return c

    def _host_endpoint(self):
        host = self._host()
        if host is None:
            return None
        return self.app.store.resolve(host, host.endpoints[self.app.sessions.ssh_endpoint(host)])

    def _ssh(self, cmd: list, timeout: float = 30) -> str:
        if self.opt("sudo", False):
            cmd = ["sudo", "-n", *cmd]
        return self.app.sessions.run_ssh(self._host(), cmd, timeout=timeout)

    def _api_token(self) -> str:
        if self._token is None:
            token = self.opt("token_id")
            secret = self.secret() if token else None
            self._token = f"PVEAPIToken={token}={secret}" if token and secret else ""
        return self._token

    def use_api(self) -> bool:
        if not self.opt("host"):
            return True
        return not self._api_down and bool(self._api_token())

    def _ssh_call(self, path: str, method: str, timeout: float):
        p, _s, query = path.partition("?")
        args = []
        for k, v in parse.parse_qsl(query):
            args += [f"--{k}", v]
        verb = "create" if method == "POST" else "get"
        out = self._ssh(["pvesh", verb, p, *args, "--output-format", "json"], timeout=timeout + 15)
        try:
            return json.loads(out) if out.strip() else None
        except ValueError:
            raise VmcError(_("Unexpected output from {name}.").format(name="pvesh"))

    def _context(self):
        if self._ctx is None:
            ca = self.opt("ca_file")
            try:
                ctx = ssl.create_default_context(cafile=os.path.expanduser(ca) if ca else None)
            except OSError as e:
                raise VmcError(_("Cannot load the CA certificate: {error}").format(error=e))
            if not self.opt("verify", True):
                ctx.check_hostname = False
                ctx.verify_mode = ssl.CERT_NONE
            self._ctx = ctx
        return self._ctx

    def _api(self, path: str, method: str = "GET", timeout: float = 15):
        base = self.opt("url").rstrip("/")
        if not base.startswith("https://"):
            raise VmcError(_("The Proxmox API URL must use https."))
        token = self._api_token()
        if not token:
            raise VmcError(_("A Proxmox API token ID and secret are required."))
        req = request.Request(f"{base}/api2/json{path}", method=method,
                              data=b"" if method == "POST" else None)
        req.add_header("Authorization", token)
        try:
            with request.urlopen(req, timeout=timeout, context=self._context()) as r:
                return json.load(r).get("data")
        except error.HTTPError as e:
            cls = ApiUnavailable if e.code in (401, 502, 503, 504) else VmcError
            raise cls(f"Proxmox: {e.code} {e.reason}")
        except (OSError, http.client.HTTPException) as e:
            raise ApiUnavailable(f"Proxmox: {e}")
        except ValueError as e:
            raise VmcError(f"Proxmox: {e}")

    def _call(self, path: str, method: str = "GET", timeout: float = 15, fallback: bool = True):
        if not self.use_api():
            return self._ssh_call(path, method, timeout)
        try:
            return self._api(path, method, timeout)
        except ApiUnavailable as e:
            if not fallback or not self.opt("host"):
                raise
            log.warning("%s; falling back to SSH", e)
            self._api_down = True
            return self._ssh_call(path, method, timeout)

    def _resources(self) -> list:
        return list(self._call("/cluster/resources?type=vm") or [])

    def status(self):
        return {f"{r['type']}/{r['node']}/{r['vmid']}": norm_state(r.get("status", "")) for r in self._resources()}

    def _route(self) -> str:
        host = self._host()
        if host is None or not self.opt("via_host", True):
            return ""
        store = self.app.store
        e = self._host_endpoint()
        hops = list(self.app.sessions.hops_for(e))
        ident = e.options.get("identity")
        h, p = protocols.get("ssh").target(e)
        hops.append(Hop("ssh", h, p, e.user, e.credential,
                        {"identity": ident} if ident else {}))
        name = _("via {route}").format(route=host.name)
        for r in store.routes.values():
            if r.name == name and r.hops == hops:
                return r.id
        return store.save("routes", Route(name=name, hops=hops)).id

    def _machine(self, r: dict, cfg: dict, ip: str, route: str = "", ips=None) -> Machine:
        kind, node, vmid = r["type"], r["node"], r["vmid"]
        tags = [t for t in re.split(r"[;,]", r.get("tags", "") or cfg.get("tags", "") or "") if t]
        return Machine(
            external_id=f"{kind}/{node}/{vmid}",
            name=r.get("name") or str(vmid),
            os="windows" if cfg.get("ostype") in ("w2k", "w2k3", "w2k8", "wxp", "wvista", "win10", "win11") else guess_os(cfg.get("ostype"), r.get("name")),
            state=norm_state(r.get("status", "")),
            private=ip,
            user=self.opt("user") or cfg.get("ciuser") or "",
            description=(cfg.get("description") or "").strip(),
            tags=tags,
            route=route,
            salt=str(vmid),
            template=bool(r.get("template")),
            metadata={"vmid": str(vmid), "node": node, "type": kind,
                      "template": "1" if r.get("template") else "",
                      "ostype": cfg.get("ostype", ""),
                      "cpus": str(r.get("maxcpu", "")),
                      "memory_mb": str(int(r.get("maxmem", 0)) // (1024 * 1024)),
                      "disk_gb": str(round(int(r.get("maxdisk", 0)) / (1 << 30), 1)) if r.get("maxdisk") else "",
                      "mac": (config_macs(cfg) or [""])[0],
                      "bridge": (re.search(r"(?:^|,)bridge=([^,]+)", str(cfg.get("net0", ""))) or [None, ""])[1],
                      **ip_metadata([], uniq_ips(ips or [], [ip] if ip else []))},
        )

    def _known_ip(self, r: dict) -> str:
        c = self.app.store.find_external(self.account.id, f"{r['type']}/{r['node']}/{r['vmid']}")
        e = c.primary if c else None
        if e is None:
            return ""
        fb = e.options.get("fallback")
        if isinstance(fb, dict):
            return fb.get("host", "")
        if self.opt("portmap", False) and e.port:
            return ""
        return e.host

    def _neighbors(self) -> dict:
        try:
            out = self._ssh(["ip", "-4", "-j", "neigh"], timeout=15)
            rows = json.loads(out or "[]")
        except (VmcError, ValueError):
            return {}
        neigh = {}
        for n in rows:
            if n.get("lladdr"):
                neigh.setdefault(n["lladdr"].lower(), n["dst"])
        return neigh

    def _discover_api(self) -> list:
        resources = self._resources()
        if self._api_down:
            return self._discover_ssh()

        def one(r):
            kind, node, vmid = r["type"], r["node"], r["vmid"]
            path = f"/nodes/{parse.quote(node)}/{kind}/{int(vmid)}"
            item = {"resource": r, "config": {}}
            try:
                item["config"] = self._call(f"{path}/config", fallback=False) or {}
            except VmcError:
                return item
            cfg = item["config"]
            if config_ip(cfg) or r.get("status") != "running":
                return item
            try:
                if kind == "qemu" and agent_enabled(cfg):
                    item["agent"] = self._call(f"{path}/agent/network-get-interfaces", timeout=5, fallback=False)
                elif kind == "lxc":
                    item["interfaces"] = self._call(f"{path}/interfaces", timeout=5, fallback=False)
            except VmcError:
                pass
            return item

        with ThreadPoolExecutor(6) as pool:
            items = list(pool.map(one, resources))
        return self._build(items, None)

    def _discover_ssh(self) -> list:
        out = self._ssh(["python3", "-c", _COLLECT], timeout=120)
        try:
            data = json.loads(out)
        except ValueError:
            raise VmcError(_("Unexpected output from {name}.").format(name="pvesh"))
        return self._build(data.get("items", []), data.get("neigh", {}))

    def _build(self, items: list, neigh) -> list:
        route = self._route()
        he = self._host_endpoint()
        sudo = "sudo " if self.opt("sudo", False) else ""
        map_host, map_route = "", "direct"
        if self.opt("portmap", False):
            map_host = self.opt("portmap_host") or (he.host if he else parse.urlsplit(self.opt("url")).hostname or "")
            if he is not None and map_host == he.host and he.route:
                map_route = he.route
        ms = []
        for item in items:
            r = item["resource"]
            cfg = item.get("config", {})
            macs = config_macs(cfg)
            found = uniq_ips(config_ips(cfg), agent_ips(item.get("agent"), macs), lxc_ips(item.get("interfaces")))
            ip = found[0] if found else ""
            if not ip:
                if neigh is None:
                    ip = self._known_ip(r)
                    if not ip and he is not None and macs:
                        neigh = self._neighbors()
                if not ip and neigh:
                    ip = next((neigh[m] for m in macs if m in neigh), "")
            found = uniq_ips(found, [ip] if ip else [])
            m = self._machine(r, cfg, ip, route, found)
            vmid = int(r["vmid"])
            ports = portmap(vmid) if map_host else {}
            if ports:
                m.portmap = {"host": map_host, "route": map_route, "ports": ports}
                proto = self.account.protocol or protocols.default_for_os(m.os)
                if proto != "ssh" and self.account.address != "private":
                    opts = {"provider_extra": "ssh"}
                    if ip and route:
                        opts["fallback"] = {"host": ip, "port": 0, "route": route, "mapped": [map_host, ports[22]]}
                    m.extra.append({"protocol": "ssh", "host": map_host, "port": ports[22], "user": m.user,
                                    "route": map_route, "options": opts, "label": "SSH"})
            if self.opt("vnc", False):
                proto = self.account.protocol or protocols.default_for_os(m.os)
                if proto not in ("vnc", "tigervnc"):
                    opts = {"provider_extra": "vnc"}
                    x = {"protocol": "tigervnc", "host": ip, "port": 0, "user": m.user, "route": route,
                         "options": opts, "label": "VNC"}
                    if ports and self.account.address != "private":
                        if ip and route:
                            opts["fallback"] = {"host": ip, "port": 0, "route": route,
                                                "mapped": [map_host, ports[5900]]}
                        x.update(host=map_host, port=ports[5900], route=map_route)
                    if x["host"]:
                        m.extra.append(x)
            if he is not None:
                cmd = ""
                if r["type"] == "lxc":
                    cmd = f"{sudo}pct enter {vmid}"
                elif "serial" in str(cfg.get("vga", "")):
                    cmd = f"{sudo}qm terminal {vmid}"
                if cmd:
                    opts = {"command": cmd, "provider_extra": "console"}
                    if he.options.get("identity"):
                        opts["identity"] = he.options["identity"]
                    m.extra.append({"protocol": "ssh", "host": he.host, "port": he.port, "user": he.user,
                                    "credential": he.credential, "route": he.route or "direct",
                                    "options": opts, "label": _("Console")})
            ms.append(m)
        return ms

    def discover(self):
        if self.use_api():
            return self._discover_api()
        return self._discover_ssh()

    def power(self, external_id, action):
        kind, node, vmid = external_id.split("/")
        verb = {"start": "start", "stop": "shutdown", "reboot": "reboot"}[action]
        self._call(f"/nodes/{parse.quote(node)}/{kind}/{int(vmid)}/status/{verb}", "POST")
