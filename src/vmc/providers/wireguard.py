# Copyright (C) 2026 Lenik <vmcontacts@bodz.net>
# SPDX-License-Identifier: AGPL-3.0-or-later

from __future__ import annotations

import getpass
import ipaddress
import os
import re
import shutil
import socket
import subprocess
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from .. import geoip, plat
from ..i18n import N_, _
from ..model import OFFLINE, ONLINE, Option, VmcError
from . import Machine, Provider, guess_os, register, run_json

KINDS = ("wireguard", "amneziawg")
ALIAS = re.compile(r"^([^.]+)\.\d+$")


@dataclass
class Peer:
    name: str
    ip: str
    dev: str
    network: str
    online: bool = False
    user: str = ""
    port: int = 22
    os: str = ""
    pretty: str = ""


def _words(value: str) -> list:
    return [w for w in re.split(r"[,\s]+", value or "") if w]


def parse_hosts(text: str) -> list:
    out = []
    for line in text.splitlines():
        parts = line.split("#", 1)[0].split()
        if len(parts) < 2:
            continue
        try:
            ip = ipaddress.ip_address(parts[0].split("%", 1)[0])
        except ValueError:
            continue
        out.append((ip, parts[1:]))
    return out


def networks(links: list, routes: list, only=()) -> tuple:
    """Return ({dev: kind}, [(network, dev)]) for WireGuard interfaces."""
    devs = {}
    for link in links:
        name = link.get("ifname", "")
        kind = (link.get("linkinfo") or {}).get("info_kind", "")
        if (name in only) if only else (kind in KINDS):
            devs[name] = kind or "wireguard"
    nets = []
    for r in routes:
        dev, dst = r.get("dev", ""), r.get("dst", "")
        if dev not in devs or r.get("type", "unicast") != "unicast" or dst in ("", "default"):
            continue
        try:
            net = ipaddress.ip_network(dst, strict=False)
        except ValueError:
            continue
        # Full-tunnel routes would match every entry in the hosts file.
        if net.prefixlen <= 1 or net.is_link_local or net.is_multicast:
            continue
        if (net, dev) not in nets:
            nets.append((net, dev))
    return devs, nets


def find_peers(hosts: list, nets: list, local=()) -> list:
    peers, seen = [], set()
    for ip, names in hosts:
        if ip in local or ip in seen:
            continue
        match = max(((n, d) for n, d in nets if ip.version == n.version and ip in n),
                    key=lambda x: x[0].prefixlen, default=None)
        if match:
            seen.add(ip)
            peers.append(Peer(names[0], str(ip), match[1], str(match[0])))
    return peers


def group_peers(peers: list) -> dict:
    groups: dict = {}
    for p in peers:
        m = ALIAS.match(p.name)
        groups.setdefault(m.group(1) if m else p.name, []).append(p)
    for items in groups.values():
        items.sort(key=lambda p: (ipaddress.ip_network(p.network).num_addresses == 1,
                                  ipaddress.ip_address(p.ip).version, ipaddress.ip_address(p.ip)))
    return groups


def ssh_settings(host: str) -> tuple:
    if not shutil.which("ssh"):
        return "", 22
    try:
        r = subprocess.run(["ssh", "-G", "--", host], stdin=subprocess.DEVNULL, capture_output=True, timeout=3)
    except (OSError, subprocess.TimeoutExpired):
        return "", 22
    cfg = dict(line.split(" ", 1) for line in r.stdout.decode(errors="replace").splitlines() if " " in line)
    try:
        port = int(cfg.get("port", 22))
    except ValueError:
        port = 22
    return cfg.get("user", ""), port


def parse_os_release(text: str) -> tuple:
    from ..distro import from_os_release
    return from_os_release(text)


def probe_users(settings=None, endpoint_user: str = "") -> list:
    """SSH users to try for a distro query: bot first, then the contact user."""
    settings = settings or {}
    out = []
    bot = str(settings.get("kdp_user") or "bot").strip() or "bot"
    out.append(bot)
    if endpoint_user and endpoint_user not in out:
        out.append(endpoint_user)
    return out


def remote_os(host: str, user: str = "", port: int = 22, users=None) -> tuple:
    """Read uname and os-release over SSH. Empty result if the host cannot be queried."""
    if not host or not shutil.which("ssh"):
        return "", ""
    tried = []
    for cand in list(users or []) + ([user] if user else []) + [""]:
        if cand not in tried:
            tried.append(cand)
    cmd = ("uname -s; "
           "if [ -f /etc/os-release ]; then cat /etc/os-release; "
           "elif [ -f /usr/lib/os-release ]; then cat /usr/lib/os-release; fi")
    for cand in tried:
        dest = f"{cand}@{host}" if cand else host
        argv = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=3",
                "-o", "StrictHostKeyChecking=accept-new", "-o", "NumberOfPasswordPrompts=0"]
        if port and int(port) != 22:
            argv += ["-p", str(int(port))]
        argv += ["--", dest, cmd]
        try:
            r = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, timeout=8)
        except (OSError, subprocess.TimeoutExpired):
            continue
        text = r.stdout.decode(errors="replace")
        if text.strip():
            return parse_os_release(text)
    return "", ""


def reachable(ip: str, port: int, timeout: float = 2.0) -> bool:
    try:
        with socket.create_connection((ip, port), timeout):
            return True
    except OSError:
        return False


def peer_addresses(devs: dict) -> list:
    """Single-host AllowedIPs from wg/awg when the interfaces are readable."""
    out = []
    for tool in ("wg", "awg"):
        if not shutil.which(tool):
            continue
        try:
            r = subprocess.run([tool, "show", "all", "allowed-ips"], stdin=subprocess.DEVNULL,
                               capture_output=True, timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            continue
        for line in r.stdout.decode(errors="replace").splitlines():
            parts = line.split()
            if len(parts) < 3 or parts[0] not in devs:
                continue
            for cidr in parts[2:]:
                try:
                    net = ipaddress.ip_network(cidr, strict=False)
                except ValueError:
                    continue
                if net.num_addresses == 1 and (net, parts[0]) not in out:
                    out.append((net, parts[0]))
    return out


def _text(argv: list) -> str:
    try:
        r = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return r.stdout.decode(errors="replace")


def parse_bsd(ifconfig: str, netstat: str) -> tuple:
    """Turn macOS ifconfig and netstat output into iproute2-style records."""
    links, addrs, cur = [], [], None
    for line in ifconfig.splitlines():
        m = re.match(r"^([\w.-]+): flags=\w+<([^>]*)>", line)
        if m:
            cur = {"ifname": m.group(1)}
            if m.group(1).startswith(("utun", "wg", "awg")) and "POINTOPOINT" in m.group(2):
                cur["linkinfo"] = {"info_kind": "amneziawg" if m.group(1).startswith("awg") else "wireguard"}
            links.append(cur)
            continue
        m = re.match(r"\s+inet6?\s+(\S+)", line)
        if m and cur:
            addrs.append(m.group(1))
            if "linkinfo" in cur and m.group(1).startswith("fe80") and not cur.get("_v4"):
                cur["_ll"] = True
            elif "linkinfo" in cur:
                cur["_v4"] = True
    # macOS keeps several system utun devices that only carry link-local addresses.
    for link in links:
        if link.pop("_ll", False) and not link.get("_v4"):
            link.pop("linkinfo", None)
        link.pop("_v4", None)
    routes = []
    for line in netstat.splitlines():
        parts = line.split()
        if len(parts) < 4 or parts[0] in ("Destination", "default") or ":" in parts[0] and parts[0].endswith(":"):
            continue
        dst, dev = parts[0], parts[3]
        if not re.match(r"^[0-9a-fA-F:.]+(/\d+)?$", dst):
            continue
        addr, _s, bits = dst.partition("/")
        if ":" not in addr:
            octets = addr.split(".")
            if len(octets) < 4:
                bits = bits or str(8 * len(octets))
                addr = ".".join(octets + ["0"] * (4 - len(octets)))
        routes.append({"dst": f"{addr}/{bits}" if bits else addr, "dev": dev})
    return links, routes, addrs


def macos_network() -> tuple:
    return parse_bsd(_text(["ifconfig"]), _text(["netstat", "-rn", "-f", "inet"]) + _text(["netstat", "-rn", "-f", "inet6"]))


def windows_network() -> tuple:
    script = ("$a=@(Get-NetAdapter | Select-Object Name,InterfaceDescription);"
              "$r=@(Get-NetRoute | Select-Object InterfaceAlias,DestinationPrefix);"
              "$i=@(Get-NetIPAddress | Select-Object -ExpandProperty IPAddress);"
              "@{a=$a;r=$r;i=$i} | ConvertTo-Json -Depth 3 -Compress")
    data = run_json(["powershell", "-NoProfile", "-NonInteractive", "-Command", script]) or {}
    links = []
    for a in data.get("a") or []:
        desc = (a.get("InterfaceDescription") or "").lower()
        link = {"ifname": a.get("Name", "")}
        if "amnezia" in desc:
            link["linkinfo"] = {"info_kind": "amneziawg"}
        elif "wireguard" in desc:
            link["linkinfo"] = {"info_kind": "wireguard"}
        links.append(link)
    routes = [{"dst": r.get("DestinationPrefix", ""), "dev": r.get("InterfaceAlias", "")} for r in data.get("r") or []]
    return links, routes, list(data.get("i") or [])


@register
class WireGuard(Provider):
    id = "wireguard"
    label = "WireGuard"
    options = (
        Option("interfaces", N_("Interfaces")),
        Option("networks", N_("Networks")),
        Option("hosts", N_("Hosts file"), "str", plat.hosts_file()),
        Option("exclude", N_("Exclude hosts")),
        Option("peers", N_("Unnamed peers"), "bool", False, hint=N_("Include unnamed peers")),
        Option("aliases", N_("Aliases"), "bool", False, hint=N_("Add connections for every alias")),
        Option("user", N_("Default user")),
    )

    def _hosts(self) -> list:
        path = os.path.expanduser(self.opt("hosts", plat.hosts_file()))
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                return parse_hosts(f.read())
        except OSError as e:
            raise VmcError(str(e))

    def _peers(self, hosts: list) -> tuple:
        only = _words(self.opt("interfaces"))
        if plat.WINDOWS or plat.MACOS:
            links, routes, addrs = (windows_network if plat.WINDOWS else macos_network)()
        else:
            links = run_json(["ip", "-j", "-d", "link", "show"]) or []
            routes = []
            for fam in ("-4", "-6"):
                routes += run_json(["ip", "-j", fam, "route", "show", "table", "all"]) or []
            addrs = [i.get("local", "") for a in run_json(["ip", "-j", "addr", "show"]) or []
                     for i in a.get("addr_info", [])]
        devs, nets = networks(links, routes, only)
        local = set()
        for a in addrs:
            try:
                local.add(ipaddress.ip_address(a.split("%", 1)[0]))
            except ValueError:
                pass
        extra = _words(self.opt("networks"))
        if extra:
            try:
                nets = [(ipaddress.ip_network(n, strict=False), "") for n in extra] + nets
            except ValueError as e:
                raise VmcError(str(e))
        if not devs and not extra:
            raise VmcError(_("No WireGuard interfaces were found."))
        peers = find_peers(hosts, nets, local)
        if self.opt("peers", False):
            known = {p.ip for p in peers}
            for net, dev in peer_addresses(devs) + nets:
                ip = net.network_address
                if net.num_addresses == 1 and ip not in local and str(ip) not in known:
                    known.add(str(ip))
                    peers.append(Peer(str(ip), str(ip), dev, str(net)))
        return devs, peers

    def discover(self):
        hosts = self._hosts()
        devs, peers = self._peers(hosts)
        skip = set(_words(self.opt("exclude")))
        groups = {k: v for k, v in group_peers(peers).items() if k not in skip}
        flat = [p for items in groups.values() for p in items]

        def probe(p: Peer) -> None:
            p.user, p.port = ssh_settings(p.name)
            p.online = reachable(p.ip, p.port)
            if p.online:
                settings = self.app.store.settings() if self.app else {}
                p.os, p.pretty = remote_os(p.name, p.user, p.port, probe_users(settings, p.user))

        if flat:
            with ThreadPoolExecutor(max_workers=min(32, len(flat))) as pool:
                list(pool.map(probe, flat))

        public = {}
        public_all = {}
        for ip, names in hosts:
            if geoip.is_public(str(ip)):
                for n in names:
                    public.setdefault(n, str(ip))
                    key = ALIAS.match(n).group(1) if ALIAS.match(n) else n
                    bucket = public_all.setdefault(key, [])
                    if str(ip) not in bucket:
                        bucket.append(str(ip))
        try:
            me = getpass.getuser()
        except Exception:
            me = ""
        default = self.opt("user")

        def user_for(p: Peer) -> str:
            return p.user if p.user and p.user != me else default

        out = []
        for name, items in groups.items():
            prev = self.app.store.find_external(self.account.id, name) if self.app else None
            before = (prev.synced or {}).get("host") if prev else None
            live = [p for p in items if p.online]
            pool_ = live or items
            best = next((p for p in pool_ if p.name == before), pool_[0])
            ifaces = list(dict.fromkeys(p.dev for p in items if p.dev))
            kinds = list(dict.fromkeys(devs.get(d, "wireguard") for d in ifaces)) or ["wireguard"]
            probed = next((p for p in items if p.os and p.os not in ("linux", "other")), None) \
                or next((p for p in items if p.os), None)
            guessed = guess_os(name, best.name)
            os_id = guessed
            pretty = ""
            if probed:
                pretty = probed.pretty or ""
                if probed.os not in ("", "linux", "other") or guessed in ("linux", "other", ""):
                    os_id = probed.os or guessed
            pubs = list(public_all.get(name) or [])
            if public.get(name) and public[name] not in pubs:
                pubs.insert(0, public[name])
            meta = {
                "wireguard_ip": best.ip,
                "wireguard_aliases": ", ".join(f"{p.name}={p.ip}" for p in items),
                "wireguard_interfaces": ", ".join(ifaces),
                "wireguard_networks": ", ".join(dict.fromkeys(p.network for p in items)),
                "public_ip": pubs[0] if pubs else public.get(name, ""),
            }
            if len(pubs) > 1:
                meta["public_ips"] = ",".join(pubs)
            if pretty:
                meta["os_release"] = pretty
            m = Machine(
                external_id=name, name=name, os=os_id or "linux",
                state=ONLINE if live else OFFLINE,
                private=best.ip, hostname=best.name, user=user_for(best), protocol="ssh",
                tags=kinds,
                metadata=meta,
            )
            if self.opt("aliases", False):
                for p in items:
                    if p is best:
                        continue
                    m.extra.append({"protocol": "ssh", "host": p.name, "port": 0, "user": user_for(p),
                                    "options": {"provider_extra": f"wg:{p.name}"}, "label": p.name})
            out.append(m)
        return out

    def status(self) -> dict:
        # Reachability is left to the regular endpoint probes.
        return {}
