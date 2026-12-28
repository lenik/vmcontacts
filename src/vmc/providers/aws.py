# Copyright (C) 2026 Lenik <vmcontacts@bodz.net>
# SPDX-License-Identifier: AGPL-3.0-or-later

from __future__ import annotations

import sys
import types

from ..i18n import N_, _
from ..model import Option, VmcError
from . import Machine, Provider, guess_os, local, norm_state, register, run_json


def _public_ips(i: dict) -> list:
    ips = [i["PublicIpAddress"]] if i.get("PublicIpAddress") else []
    for n in i.get("NetworkInterfaces") or []:
        found = [(n.get("Association") or {}).get("PublicIp")]
        found += [(a.get("Association") or {}).get("PublicIp") for a in n.get("PrivateIpAddresses") or []]
        for ip in found:
            if ip and ip not in ips:
                ips.append(ip)
    return ips


def parse(data: dict, region: str = "") -> list:
    out = []
    for res in data.get("Reservations", []):
        for i in res.get("Instances", []):
            state = i.get("State", {}).get("Name", "")
            if state == "terminated":
                continue
            tags = {t["Key"]: t.get("Value", "") for t in i.get("Tags", [])}
            iid = i["InstanceId"]
            os_name = guess_os(i.get("PlatformDetails") or i.get("Platform"))
            ips = _public_ips(i)
            nics = [n.get("NetworkInterfaceId", "") for n in i.get("NetworkInterfaces") or []]
            out.append(Machine(
                external_id=iid,
                name=tags.get("Name") or iid,
                os=os_name,
                state=norm_state(state),
                public=(ips[0] if ips else "") or i.get("PublicDnsName") or "",
                private=i.get("PrivateIpAddress", ""),
                tags=[f"{k}={v}" if v else k for k, v in tags.items() if k != "Name" and not k.startswith("aws:")],
                salt=iid,
                metadata={
                    "instance_id": iid,
                    "instance_type": i.get("InstanceType", ""),
                    "region": region,
                    "zone": i.get("Placement", {}).get("AvailabilityZone", ""),
                    "image": i.get("ImageId", ""),
                    "vpc": i.get("VpcId", ""),
                    "private_ip": i.get("PrivateIpAddress", ""),
                    "public_ip": ips[0] if ips else "",
                    "public_ips": ",".join(ips) if len(ips) > 1 else "",
                    "nics": ",".join(n for n in nics if n),
                },
            ))
    return out


def _boto():
    try:
        import OpenSSL  # noqa: F401
    except ImportError:
        pass
    except Exception:  # noqa: BLE001 - a mismatched pyOpenSSL breaks botocore
        try:
            import urllib3.contrib  # noqa: F401

            sys.modules.setdefault("urllib3.contrib.pyopenssl", types.ModuleType("urllib3.contrib.pyopenssl"))
        except ImportError:
            pass
    try:
        import boto3
    except ImportError:
        return None
    return boto3


@register
class AWS(Provider):
    id = "aws"
    label = "AWS EC2"
    options = (
        Option("profile", N_("Profile")),
        Option("region", N_("Region")),
        Option("user", N_("Default user")),
    )
    actions = ("start", "stop", "reboot")

    def _regions(self) -> list:
        _k, _s, default = local.aws_credentials(self.opt("profile"))
        return local.regions("aws", self.opt("region"), default)

    def _call(self, op: str, region: str = "", **params):
        profile = self.opt("profile") or None
        region = region or self.opt("region") or None
        boto3 = _boto()
        if boto3 is not None:
            try:
                key, secret = ("", "") if profile else local.aws_fallback()
                if key and secret:
                    session = boto3.Session(aws_access_key_id=key, aws_secret_access_key=secret,
                                            region_name=region)
                else:
                    session = boto3.Session(profile_name=profile, region_name=region)
                client = session.client("ec2")
                if op == "describe_instances":
                    res = []
                    for page in client.get_paginator(op).paginate(**params):
                        res += page.get("Reservations", [])
                    return {"Reservations": res}
                return getattr(client, op)(**params)
            except Exception as e:
                raise VmcError(str(e))
        argv = ["aws", "ec2", op.replace("_", "-"), "--output", "json"]
        if profile:
            argv += ["--profile", profile]
        if region:
            argv += ["--region", region]
        if "InstanceIds" in params:
            argv += ["--instance-ids", *params["InstanceIds"]]
        return run_json(argv)

    def discover(self):
        ms = []
        for region in self._regions() or [""]:
            ms += parse(self._call("describe_instances", region), region)
        for m in ms:
            m.user = self.opt("user")
        local.annotate("aws", ms)
        return ms

    def power(self, external_id, action):
        c = self.app.store.find_external(self.account.id, external_id)
        region = c.metadata.get("region", "") if c else ""
        if not region:
            region = (self._regions() or [""])[0]
        if not region:
            raise VmcError(_("No region is configured."))
        self._call(f"{action}_instances", region, InstanceIds=[external_id])
