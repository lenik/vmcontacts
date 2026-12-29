# Copyright (C) 2026 Lenik <vmcontacts@bodz.net>
# SPDX-License-Identifier: AGPL-3.0-or-later

from __future__ import annotations

import copy
import dataclasses
import uuid
from dataclasses import dataclass, field
from typing import Any, Optional

from .distro import OS_TYPES

GROUP_KINDS = ("folder", "site", "datacenter", "rack", "cluster", "cloud", "network", "environment",
               "project", "team", "service")
GROUP_SORTS = ("", "name", "state", "os", "last_used", "latency")

ONLINE = "online"
OFFLINE = "offline"
STOPPED = "stopped"
UNKNOWN = "unknown"
CONNECTED = "connected"
STATES = (ONLINE, OFFLINE, STOPPED, UNKNOWN, CONNECTED)


class VmcError(Exception):
    pass


def new_id() -> str:
    return uuid.uuid4().hex


def _load(cls, data: dict):
    names = {f.name for f in dataclasses.fields(cls)}
    return cls(**{k: copy.deepcopy(v) for k, v in data.items() if k in names})


@dataclass
class Option:
    """One configurable field declared by a plugin."""

    key: str
    label: str
    kind: str = "str"  # str, int, bool, choice, secret, contact
    default: Any = ""
    choices: tuple = ()
    hint: str = ""


@dataclass
class Endpoint:
    protocol: str = "ssh"
    host: str = ""
    port: int = 0
    user: str = ""
    credential: str = ""
    route: str = ""
    options: dict = field(default_factory=dict)
    label: str = ""

    @classmethod
    def from_dict(cls, data: dict) -> "Endpoint":
        return _load(cls, data)


@dataclass
class Contact:
    name: str = ""
    id: str = field(default_factory=new_id)
    description: str = ""
    icon: str = ""
    os: str = "linux"
    group: str = ""
    tags: list = field(default_factory=list)
    metadata: dict = field(default_factory=dict)
    endpoints: list = field(default_factory=list)
    provider: str = ""
    external_id: str = ""
    favorite: bool = False
    last_used: float = 0.0
    monitor: Optional[bool] = None
    template: bool = False
    stale: bool = False
    state: str = UNKNOWN
    state_time: float = 0.0
    latency: float = 0.0
    public_ip: str = ""
    geo: dict = field(default_factory=dict)
    # None picks the default from the detected region.
    prefer_ip: Optional[bool] = None
    # Values last written by the provider, used to detect user edits.
    synced: dict = field(default_factory=dict)

    @property
    def primary(self) -> Optional[Endpoint]:
        return self.endpoints[0] if self.endpoints else None

    def to_dict(self) -> dict:
        return dataclasses.asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "Contact":
        c = _load(cls, data)
        c.endpoints = [Endpoint.from_dict(e) for e in data.get("endpoints", [])]
        return c

    def clone(self, name: str = "") -> "Contact":
        c = Contact.from_dict(self.to_dict())
        c.id = new_id()
        c.name = name or self.name
        c.provider = ""
        c.external_id = ""
        c.synced = {}
        c.stale = False
        c.template = False
        c.last_used = 0.0
        c.state = UNKNOWN
        c.state_time = 0.0
        c.latency = 0.0
        return c


@dataclass
class Group:
    name: str = ""
    id: str = field(default_factory=new_id)
    parent: str = ""
    icon: str = ""
    # user, credential, route, monitor, identity, protocol, os
    defaults: dict = field(default_factory=dict)
    query: str = ""  # non-empty for smart groups
    kind: str = "folder"
    description: str = ""
    color: str = ""
    tags: list = field(default_factory=list)
    metadata: dict = field(default_factory=dict)
    order: int = 0
    sort: str = ""

    def to_dict(self) -> dict:
        return dataclasses.asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "Group":
        return _load(cls, data)


@dataclass
class Hop:
    kind: str = "ssh"
    host: str = ""
    port: int = 0
    user: str = ""
    credential: str = ""
    options: dict = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: dict) -> "Hop":
        return _load(cls, data)


@dataclass
class Route:
    name: str = ""
    id: str = field(default_factory=new_id)
    hops: list = field(default_factory=list)

    def to_dict(self) -> dict:
        return dataclasses.asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "Route":
        r = _load(cls, data)
        r.hops = [Hop.from_dict(h) for h in data.get("hops", [])]
        return r


@dataclass
class ProviderAccount:
    name: str = ""
    kind: str = ""
    id: str = field(default_factory=new_id)
    options: dict = field(default_factory=dict)
    credential: str = ""
    group: str = ""
    address: str = "auto"  # auto, public, private
    protocol: str = ""
    auto_sync: bool = False

    def to_dict(self) -> dict:
        return dataclasses.asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "ProviderAccount":
        return _load(cls, data)


@dataclass
class ConnectionLog:
    id: int
    contact: str
    name: str
    endpoint: str
    route: str
    started: float
    ended: Optional[float]
    status: Optional[int]
    detail: str = ""


@dataclass
class StateSample:
    contact: str
    time: float
    state: str
    latency: float = 0.0


@dataclass
class PortForward:
    name: str = ""
    id: str = field(default_factory=new_id)
    contact: str = ""
    kind: str = "L"  # L, R, D
    spec: str = ""

    def to_dict(self) -> dict:
        return dataclasses.asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "PortForward":
        return _load(cls, data)


DEFAULT_SETTINGS = {
    "view": "icon",
    "explorer_view": "list",
    "theme": "",
    "terminal": "",
    "log_connections": True,
    "log_days": 90,
    "log_max": 5000,
    "monitor": True,
    "interval": 30,
    "hidden_interval": 180,
    "max_backoff": 900,
    "timeout": 3,
    "concurrency": 32,
    "per_route": 4,
    "probe": "tcp",
    "provider_interval": 120,
    "alerts": True,
    "history_days": 30,
    "tray": True,
    "ssh_multiplex": True,
    "geoip": True,
    "geoip_online": True,
    "clients": {},
    "kdp_enabled": False,
    "kdp_command": "kdp",
    "kdp_user": "bot",
    "kdp_profile": "default",
    "kdp_passphrase": "",
    "kdp_master": "",
    "kdp_login": "bot",
    "cloud_url": "",
    "cloud_key": "",
    "cloud_rev": 0,
    "cloud_hash": "",
    "cloud_insecure": True,
}
