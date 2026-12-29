# Copyright (C) 2026 Lenik <vmcontacts@bodz.net>
# SPDX-License-Identifier: AGPL-3.0-or-later

from __future__ import annotations

import re
import sys
import types

from ..i18n import N_, _
from ..model import Option, VmcError
from . import Machine, Provider, guess_os, ip_metadata, local, norm_state, register, run_json, uniq_ips


def _public_ips(i: dict) -> list:
    ips = [i.get("PublicIpAddress")]
    for n in i.get("NetworkInterfaces") or []:
        ips.append((n.get("Association") or {}).get("PublicIp"))
        ips += [(a.get("Association") or {}).get("PublicIp") for a in n.get("PrivateIpAddresses") or []]
        ips += [a.get("Ipv6Address") for a in n.get("Ipv6Addresses") or []]
    if i.get("Ipv6Address"):
        ips.append(i.get("Ipv6Address"))
    return uniq_ips(ips)


def _private_ips(i: dict) -> list:
    ips = [i.get("PrivateIpAddress")]
    for n in i.get("NetworkInterfaces") or []:
        ips.append(n.get("PrivateIpAddress"))
        ips += [a.get("PrivateIpAddress") for a in n.get("PrivateIpAddresses") or []]
    return uniq_ips(ips)


def parse(data: dict, region: str = "") -> list:
    out = []
    for res in data.get("Reservations", []):
        for i in res.get("Instances", []):
            state = i.get("State", {}).get("Name", "")
            if state == "terminated":
                continue
            tags = {t["Key"]: t.get("Value", "") for t in i.get("Tags", [])}
            iid = i["InstanceId"]
            image_id = i.get("ImageId") or ""
            image_name = i.get("ImageName") or image_id
            os_name = guess_os(i.get("PlatformDetails"), i.get("Platform"), image_name,
                               tags.get("Name"), image_id)
            ips = _public_ips(i)
            privs = _private_ips(i)
            nics = [n.get("NetworkInterfaceId", "") for n in i.get("NetworkInterfaces") or []]
            meta = {
                "instance_id": iid,
                "instance_type": i.get("InstanceType", ""),
                "region": region,
                "zone": i.get("Placement", {}).get("AvailabilityZone", ""),
                "image": image_name,
                "image_id": image_id,
                "vpc": i.get("VpcId", ""),
                "nics": ",".join(n for n in nics if n),
            }
            meta.update(ip_metadata(ips, privs))
            out.append(Machine(
                external_id=iid,
                name=tags.get("Name") or iid,
                os=os_name,
                state=norm_state(state),
                public=(ips[0] if ips else "") or i.get("PublicDnsName") or "",
                private=privs[0] if privs else "",
                tags=[f"{k}={v}" if v else k for k, v in tags.items() if k != "Name" and not k.startswith("aws:")],
                salt=iid,
                metadata=meta,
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
        if "ImageIds" in params:
            argv += ["--image-ids", *params["ImageIds"]]
        return run_json(argv)

    def discover(self):
        ms = []
        for region in self._regions() or [""]:
            found = parse(self._call("describe_instances", region), region)
            self._fill_images(found, region)
            ms += found
        for m in ms:
            m.user = self.opt("user")
        local.annotate("aws", ms)
        return ms

    def _image_id(self, machine) -> str:
        meta = machine.metadata or {}
        for key in ("image_id", "image"):
            value = str(meta.get(key) or "")
            if value.startswith("ami-"):
                return value
        return ""

    def _describe_images(self, region: str, ids: list) -> dict:
        found = {}
        ids = [i for i in ids if i]
        for i in range(0, len(ids), 100):
            batch = ids[i:i + 100]
            try:
                data = self._call("describe_images", region, ImageIds=batch)
            except VmcError:
                data = {"Images": []}
                for image_id in batch:
                    try:
                        one = self._call("describe_images", region, ImageIds=[image_id])
                    except VmcError:
                        continue
                    data["Images"] = list(data.get("Images") or []) + list(one.get("Images") or [])
            for img in data.get("Images") or []:
                found[img.get("ImageId")] = img
        return found

    def _fill_images(self, machines, region: str) -> None:
        ids = sorted({self._image_id(m) for m in machines if self._image_id(m)})
        if not ids:
            return
        images = self._describe_images(region, ids)
        copied = re.compile(
            r"(?:Copied|SourceAmi)\s+(ami-[0-9a-f]+)(?:\s+from\s+|\s+in\s+)?([a-z0-9-]+)?", re.I)
        for m in machines:
            image_id = self._image_id(m)
            if image_id:
                m.metadata["image_id"] = image_id
            img = images.get(image_id)
            if not img:
                continue
            name = img.get("Name") or ""
            desc = img.get("Description") or ""
            hints = [m.os, name, desc, img.get("PlatformDetails"), img.get("Platform"), m.name]
            src = copied.search(desc)
            origin = {}
            if src:
                origin_region = src.group(2) or region
                try:
                    origin = self._describe_images(origin_region, [src.group(1)]).get(src.group(1)) or {}
                except VmcError:
                    origin = {}
                hints.extend([origin.get("Name"), origin.get("Description"), origin.get("PlatformDetails"),
                              origin.get("Platform")])
                if origin.get("Name"):
                    m.metadata["image_origin"] = origin["Name"]
            label = name or desc or image_id
            if m.metadata.get("image_origin") and (not name or name == image_id):
                label = m.metadata["image_origin"]
            m.metadata["image"] = label
            if desc:
                m.metadata["image_description"] = desc
            version = origin.get("Name") or name
            if version:
                m.metadata["image_name"] = version
            m.os = guess_os(*hints)

    def power(self, external_id, action):
        c = self.app.store.find_external(self.account.id, external_id)
        region = c.metadata.get("region", "") if c else ""
        if not region:
            region = (self._regions() or [""])[0]
        if not region:
            raise VmcError(_("No region is configured."))
        self._call(f"{action}_instances", region, InstanceIds=[external_id])
