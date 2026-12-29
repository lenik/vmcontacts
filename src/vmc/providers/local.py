# Copyright (C) 2026 Lenik <vmcontacts@bodz.net>
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Cloud credentials and host hints from chaddr and the local CLI configs."""

from __future__ import annotations

import configparser
import json
import os
from pathlib import Path

from ..geoip import resolve

AWS_ALIASES = {"sg1": "ap-southeast-1", "kr1": "ap-northeast-2", "hk1": "ap-east-1", "jp1": "ap-northeast-1",
               "jp2": "ap-northeast-3", "au1": "ap-southeast-2", "us1": "us-west-1", "us2": "us-east-1"}
ALIYUN_ALIASES = {"cn1": "cn-hangzhou", "cn2": "cn-shanghai", "cn3": "cn-beijing", "sg1": "ap-southeast-1",
                  "hk1": "cn-hongkong"}


def _json(path: Path) -> dict:
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return d if isinstance(d, dict) else {}


def chaddr_dir() -> Path:
    from ..plat import config_home

    return config_home() / "chaddr"


def chaddr_config() -> dict:
    raw = _json(chaddr_dir() / "chaddr.conf")
    return {k.lstrip("-").replace("-", "_"): str(v) for k, v in raw.items()
            if not k.startswith("_") and isinstance(v, (str, int))}


def chaddr_profiles() -> list:
    root = Path(os.environ.get("CHADDR_PROFILE_DIR") or chaddr_dir() / "profile").expanduser()
    out = []
    try:
        files = sorted(p for p in root.iterdir() if p.is_file() and not p.name.startswith("."))
    except OSError:
        return out
    for p in files:
        prof = {"name": p.name}
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        kind = ""
        for line in text.splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            k, sep, v = line.partition(":")
            k, v = k.strip().lower(), v.strip()
            if not sep or not v:
                continue
            if k == "type":
                kind = v.lower()
                if kind.startswith("aws"):
                    prof["kind"] = "aws"
                elif kind.startswith("aliyun"):
                    prof["kind"] = "aliyun"
                elif kind.startswith("gcp"):
                    prof["kind"] = "gcp"
            elif k == "region" and kind.startswith(("aws", "aliyun", "gcp")):
                aliases = AWS_ALIASES if kind.startswith("aws") else ALIYUN_ALIASES if kind.startswith("aliyun") else {}
                prof["region"] = aliases.get(v, v)
            elif k == "project" and kind.startswith("gcp"):
                prof["project"] = v
            elif k in ("description", "resolve", "instance", "nic", "eni"):
                prof.setdefault("nic" if k == "eni" else k, v)
        if prof.get("kind"):
            out.append(prof)
    return out


def _ini(path: Path) -> configparser.ConfigParser:
    cp = configparser.ConfigParser(interpolation=None)
    try:
        cp.read(path)
    except configparser.Error:
        pass
    return cp


def aws_credentials(profile: str = "") -> tuple:
    name = profile or os.environ.get("AWS_PROFILE") or "default"
    creds = _ini(Path(os.environ.get("AWS_SHARED_CREDENTIALS_FILE") or Path.home() / ".aws/credentials"))
    conf = _ini(Path(os.environ.get("AWS_CONFIG_FILE") or Path.home() / ".aws/config"))
    sec = name if name == "default" else f"profile {name}"
    region = conf.get(sec, "region", fallback="") or os.environ.get("AWS_DEFAULT_REGION", "")
    key = creds.get(name, "aws_access_key_id", fallback="")
    secret = creds.get(name, "aws_secret_access_key", fallback="")
    if not (key and secret) and not profile:
        key = os.environ.get("AWS_ACCESS_KEY_ID", "")
        secret = os.environ.get("AWS_SECRET_ACCESS_KEY", "")
        if not (key and secret):
            ch = chaddr_config()
            key = ch.get("aws_access_key_id", "")
            secret = ch.get("aws_secret_access_key") or ch.get("aws_ecret_access_key", "")
    return key, secret, region


def aws_fallback() -> tuple:
    """chaddr credentials when the AWS CLI configuration has none."""
    if os.environ.get("AWS_ACCESS_KEY_ID"):
        return "", ""
    creds = _ini(Path(os.environ.get("AWS_SHARED_CREDENTIALS_FILE") or Path.home() / ".aws/credentials"))
    if creds.get(os.environ.get("AWS_PROFILE") or "default", "aws_access_key_id", fallback=""):
        return "", ""
    ch = chaddr_config()
    return ch.get("aws_access_key_id", ""), ch.get("aws_secret_access_key") or ch.get("aws_ecret_access_key", "")


def aliyun_credentials(profile: str = "") -> tuple:
    d = _json(Path.home() / ".aliyun/config.json")
    name = profile or d.get("current") or "default"
    for p in d.get("profiles") or []:
        if p.get("name") == name and p.get("access_key_id") and p.get("access_key_secret"):
            return p["access_key_id"], p["access_key_secret"], p.get("region_id", "")
    if profile:
        return "", "", ""
    key = os.environ.get("ALIBABA_CLOUD_ACCESS_KEY_ID") or os.environ.get("ALICLOUD_ACCESS_KEY", "")
    secret = os.environ.get("ALIBABA_CLOUD_ACCESS_KEY_SECRET") or os.environ.get("ALICLOUD_SECRET_KEY", "")
    if key and secret:
        return key, secret, ""
    ch = chaddr_config()
    return ch.get("aliyun_access_key_id", ""), ch.get("aliyun_access_key_secret", ""), ""


def gcp_config() -> tuple:
    """Return (project, credentials file, proxy) from gcloud and chaddr."""
    from ..plat import config_home

    root = Path(os.environ.get("CLOUDSDK_CONFIG") or config_home() / "gcloud")
    try:
        active = (root / "active_config").read_text(encoding="utf-8", errors="replace").strip() or "default"
    except OSError:
        active = "default"
    conf = _ini(root / "configurations" / f"config_{active}")
    ch = chaddr_config()
    project = (os.environ.get("CLOUDSDK_CORE_PROJECT") or conf.get("core", "project", fallback="")
               or ch.get("gcp_project", ""))
    if not project:
        project = next((p["project"] for p in chaddr_profiles() if p["kind"] == "gcp" and p.get("project")), "")
    creds = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS") or ch.get("gcp_credentials", "")
    proxy = os.environ.get("https_proxy") or os.environ.get("HTTPS_PROXY") or ch.get("proxy", "")
    return project, creds, proxy


def regions(kind: str, configured: str, default: str) -> list:
    if configured:
        aliases = AWS_ALIASES if kind == "aws" else ALIYUN_ALIASES
        return [aliases.get(r, r) for r in configured.replace(",", " ").split()]
    out = [default] if default else []
    for p in chaddr_profiles():
        if p["kind"] == kind and p.get("region") and p["region"] not in out:
            out.append(p["region"])
    return out


def hosts_alias(ip: str, path: str = "") -> str:
    from ..plat import hosts_file

    path = path or hosts_file()
    """The first host name that the hosts file maps to ip."""
    try:
        lines = Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    for line in lines:
        parts = line.split("#", 1)[0].split()
        if len(parts) > 1 and parts[0] == ip:
            return parts[1]
    return ""


def annotate(kind: str, machines: list) -> None:
    """Attach chaddr profile names and host names to matching machines."""
    for p in chaddr_profiles():
        if p["kind"] != kind:
            continue
        host = p.get("resolve", "")
        ip = resolve(host) if host else ""
        for m in machines:
            ips = [m.public] + [x for x in (m.metadata.get("public_ips", "") + "," + m.metadata.get("ips", "")).split(",") if x]
            nics = m.metadata.get("nics", "").split(",")
            if not ((p.get("instance") and p["instance"] == m.external_id) or (p.get("nic") and p["nic"] in nics)
                    or (ip and ip in ips)):
                continue
            if ip and ip in ips:
                m.public = ip
                m.metadata["public_ip"] = ip
            alias = p["name"]
            if resolve(alias) == m.public:
                m.hostname = alias
            elif host and ip == m.public:
                m.hostname = host
            if p.get("description") and not m.description:
                m.description = p["description"]
            m.metadata["chaddr_profile"] = alias
            break
    for m in machines:
        if m.hostname or not m.public:
            continue
        if m.name and m.name != m.public and resolve(m.name) == m.public:
            m.hostname = m.name
        else:
            m.hostname = hosts_alias(m.public)
