# Copyright (C) 2026 Lenik <vmcontacts@bodz.net>
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Human-readable names and values for contact metadata."""

from __future__ import annotations

import json
import re
import time

from .i18n import N_, _

NAMES = {
    "vmid": N_("VM ID"),
    "node": N_("Node"),
    "type": N_("Type"),
    "cpus": N_("CPU cores"),
    "memory_mb": N_("Memory"),
    "disk_gb": N_("Disk"),
    "ostype": N_("Guest OS"),
    "mac": N_("MAC address"),
    "bridge": N_("Network bridge"),
    "uptime": N_("Uptime"),
    "kdp_salt": N_("kdp salt"),
    "container_id": N_("Container ID"),
    "image": N_("Image"),
    "image_id": N_("Image ID"),
    "image_name": N_("Image name"),
    "image_origin": N_("Original image"),
    "image_description": N_("Image description"),
    "distro": N_("Distribution"),
    "ports": N_("Ports"),
    "status": N_("Status"),
    "size": N_("Size"),
    "instance_id": N_("Instance ID"),
    "instance_type": N_("Instance type"),
    "server_id": N_("Server ID"),
    "flavor": N_("Flavor"),
    "region": N_("Region"),
    "zone": N_("Availability zone"),
    "vpc": N_("VPC"),
    "private_ip": N_("Private IP"),
    "private_ips": N_("Private IPs"),
    "public_ip": N_("Public IP"),
    "public_ips": N_("Public IPs"),
    "ips": N_("IP addresses"),
    "instance_name": N_("Instance name"),
    "nics": N_("Network interfaces"),
    "chaddr_profile": N_("chaddr profile"),
    "owner": N_("Owner"),
    "location": N_("Location"),
    "environment": N_("Environment"),
    "project": N_("Project"),
    "role": N_("Role"),
    "rack": N_("Rack"),
    "serial": N_("Serial number"),
    "vendor": N_("Vendor"),
    "model": N_("Model"),
    "hostname": N_("Hostname"),
    "domain": N_("Domain"),
    "created": N_("Created"),
    "expires": N_("Expires"),
}

ICONS = {
    "vmid": "id", "instance_id": "id", "instance_name": "id", "server_id": "id", "container_id": "id", "image_id": "id",
    "node": "server", "type": "box", "cpus": "cpu", "memory_mb": "stack-2", "disk_gb": "database",
    "ostype": "device-desktop", "mac": "network", "bridge": "topology-star-3", "uptime": "clock",
    "kdp_salt": "key", "image": "package", "ports": "plug", "status": "activity", "size": "database",
    "instance_type": "cpu", "flavor": "cpu", "region": "world", "zone": "world", "vpc": "network",
    "private_ip": "network", "private_ips": "network", "public_ip": "world", "public_ips": "world",
    "ips": "world", "nics": "network", "chaddr_profile": "world-pin", "owner": "user", "location": "home",
    "environment": "layers-intersect", "project": "briefcase", "role": "user-circle", "rack": "server-2",
    "serial": "id", "vendor": "building-factory-2", "model": "device-desktop", "hostname": "world",
    "domain": "world", "created": "clock", "expires": "clock",
}

TYPES = {"qemu": N_("Virtual machine (QEMU/KVM)"), "lxc": N_("LXC container")}

OSTYPES = {
    "l24": N_("Linux 2.4 kernel"), "l26": N_("Linux 2.6+ kernel"), "other": N_("Other"),
    "wxp": "Windows XP", "w2k": "Windows 2000", "w2k3": "Windows Server 2003", "w2k8": "Windows Server 2008",
    "wvista": "Windows Vista", "win7": "Windows 7 / Server 2008 R2", "win8": "Windows 8 / Server 2012",
    "win10": "Windows 10 / Server 2016-2019", "win11": "Windows 11 / Server 2022-2025", "solaris": "Solaris",
    "debian": "Debian", "ubuntu": "Ubuntu", "alpine": "Alpine Linux", "centos": "CentOS", "fedora": "Fedora",
    "archlinux": "Arch Linux", "opensuse": "openSUSE", "gentoo": "Gentoo", "unmanaged": N_("Unmanaged"),
}


def label(key: str) -> str:
    name = NAMES.get(key)
    if name:
        return _(name)
    words = re.sub(r"[_\-.]+", " ", key).strip()
    return words[:1].upper() + words[1:] if words else key


def key_for(text: str) -> str:
    """Map a displayed property name back to its stored key."""
    text = text.strip()
    if text in NAMES:
        return text
    low = text.lower()
    for k, v in NAMES.items():
        if low in (_(v).lower(), v.lower()):
            return k
    return text


def icon(key: str) -> str:
    return ICONS.get(key, "tag")


def human_bytes(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit == "B" or float(n).is_integer() else f"{n:.1f} {unit}"
        n /= 1024
    return str(n)


def human_span(sec: float) -> str:
    sec = int(sec)
    d, r = divmod(sec, 86400)
    h, r = divmod(r, 3600)
    m = r // 60
    if d:
        return _("{d}d {h}h").format(d=d, h=h)
    if h:
        return _("{h}h {m}m").format(h=h, m=m)
    return _("{m}m").format(m=m)


def _ports(value: str) -> str:
    out = []
    for part in value.split(","):
        part = part.strip()
        if not part:
            continue
        m = re.fullmatch(r"(?:\[?([^\]]*?)\]?:)?(\d+(?:-\d+)?)->(\d+(?:-\d+)?)/(\w+)", part)
        if m:
            host, hp, cp, proto = m.groups()
            where = "" if host in (None, "", "0.0.0.0", "::") else f"{host}:"
            text = f"{where}{hp} → {cp}/{proto.upper()}"
        else:
            text = part
        if text not in out:
            out.append(text)
    return ", ".join(out)


def decode(key: str, value) -> str:
    v = str(value)
    s = v.strip()
    if not s:
        return v
    if key == "type" and s in TYPES:
        return _(TYPES[s])
    if key == "ostype" and s in OSTYPES:
        return _(OSTYPES[s])
    if key == "cpus" and s.isdigit():
        return _("{n} cores").format(n=s)
    if key == "ports":
        return _ports(s)
    if key == "mac":
        return s.upper()
    if key in ("container_id", "image_id"):
        h = s[7:] if s.startswith("sha256:") else s
        return h[:12] if re.fullmatch(r"[0-9a-f]{40,64}", h) else s
    m = re.search(r"_(kb|mb|gb|tb|bytes)$", key)
    if m and re.fullmatch(r"\d+(\.\d+)?", s):
        mult = {"bytes": 1, "kb": 1024, "mb": 1 << 20, "gb": 1 << 30, "tb": 1 << 40}[m.group(1)]
        return human_bytes(float(s) * mult)
    if key in ("uptime", "duration") and s.isdigit():
        return human_span(int(s))
    if (key in ("created", "expires", "updated") or key.endswith(("_at", "_time"))) and re.fullmatch(r"\d{9,11}", s):
        return time.strftime("%Y-%m-%d %H:%M", time.localtime(int(s)))
    if s.lower() in ("true", "false"):
        return _("Yes") if s.lower() == "true" else _("No")
    if s[:1] in "[{":
        try:
            data = json.loads(s)
        except ValueError:
            return v
        if isinstance(data, list):
            return ", ".join(str(x) for x in data)
        if isinstance(data, dict):
            return ", ".join(f"{k}: {x}" for k, x in data.items())
    return v


def choices() -> list:
    return [_(v) for v in NAMES.values()]
