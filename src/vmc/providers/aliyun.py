# Copyright (C) 2026 Lenik <vmcontacts@bodz.net>
# SPDX-License-Identifier: AGPL-3.0-or-later

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import uuid
from datetime import datetime, timezone
from urllib import error, request
from urllib.parse import quote

from ..i18n import N_, _
from ..model import Option, VmcError
from . import Machine, Provider, guess_os, local, norm_state, register, run_json


def _q(v) -> str:
    return quote(str(v), safe="~")


def sign(params: dict, secret: str) -> str:
    canonical = "&".join(f"{_q(k)}={_q(v)}" for k, v in sorted(params.items()))
    msg = f"GET&%2F&{_q(canonical)}"
    digest = hmac.new((secret + "&").encode(), msg.encode(), hashlib.sha1).digest()
    return base64.b64encode(digest).decode()


def rpc(key: str, secret: str, region: str, action: str, params: dict) -> dict:
    q = {
        "Format": "JSON", "Version": "2014-05-26", "AccessKeyId": key,
        "SignatureMethod": "HMAC-SHA1", "SignatureVersion": "1.0",
        "Timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "SignatureNonce": str(uuid.uuid4()), "Action": action, "RegionId": region,
    }
    q.update({k: str(v) for k, v in params.items()})
    q["Signature"] = sign(q, secret)
    url = f"https://ecs.{region}.aliyuncs.com/?" + "&".join(f"{_q(k)}={_q(v)}" for k, v in q.items())
    try:
        with request.urlopen(url, timeout=30) as r:
            data = json.load(r)
    except error.HTTPError as e:
        try:
            data = json.load(e)
        except ValueError:
            raise VmcError(f"Aliyun API: HTTP {e.code}")
        raise VmcError(f"{data.get('Code', e.code)}: {data.get('Message', '')}")
    except (OSError, ValueError) as e:
        raise VmcError(f"Aliyun API: {getattr(e, 'reason', e)}")
    if data.get("Code"):
        raise VmcError(f"{data.get('Code')}: {data.get('Message', '')}")
    return data


def _first(seq):
    return seq[0] if seq else ""


def parse(instances: list, region: str = "") -> list:
    out = []
    for i in instances:
        iid = i["InstanceId"]
        public = _first(i.get("PublicIpAddress", {}).get("IpAddress")) or i.get("EipAddress", {}).get("IpAddress", "")
        private = _first(i.get("VpcAttributes", {}).get("PrivateIpAddress", {}).get("IpAddress")) or _first(
            i.get("InnerIpAddress", {}).get("IpAddress"))
        tags = [f"{t.get('TagKey')}={t.get('TagValue', '')}" for t in i.get("Tags", {}).get("Tag", [])
                if not str(t.get("TagKey", "")).startswith("acs:")]
        out.append(Machine(
            external_id=iid,
            name=i.get("InstanceName") or iid,
            os=guess_os(i.get("OSType"), i.get("OSNameEn") or i.get("OSName")),
            state=norm_state(i.get("Status", "")),
            public=public or "",
            private=private or "",
            description=i.get("Description", ""),
            tags=tags,
            salt=iid,
            metadata={
                "instance_id": iid,
                "instance_type": i.get("InstanceType", ""),
                "region": i.get("RegionId", region),
                "zone": i.get("ZoneId", ""),
                "image": i.get("ImageId", ""),
                "private_ip": private or "",
                "public_ip": public or "",
            },
        ))
    return out


@register
class Aliyun(Provider):
    id = "aliyun"
    label = "Aliyun ECS"
    options = (
        Option("region", N_("Region")),
        Option("profile", N_("Profile")),
        Option("access_key", N_("Access key ID")),
        Option("user", N_("Default user")),
    )
    secret_label = N_("Access key secret")
    actions = ("start", "stop", "reboot")

    def _regions(self) -> list:
        default = local.aliyun_credentials(self.opt("profile"))[2]
        return local.regions("aliyun", self.opt("region"), default) or ["cn-hangzhou"]

    def _call(self, action: str, region: str = "", **params):
        region = region or self._regions()[0]
        key = self.opt("access_key")
        if key:
            secret = self.secret()
            if not secret:
                raise VmcError(_("The access key secret is missing."))
            return rpc(key, secret, region, action, params)
        key, secret, _r = local.aliyun_credentials(self.opt("profile"))
        if key and secret:
            return rpc(key, secret, region, action, params)
        argv = ["aliyun", "ecs", action, "--RegionId", region]
        if self.opt("profile"):
            argv += ["--profile", self.opt("profile")]
        for k, v in params.items():
            argv += [f"--{k}", str(v)]
        return run_json(argv)

    def discover(self):
        ms = []
        for region in self._regions():
            items, page = [], 1
            while True:
                data = self._call("DescribeInstances", region, PageNumber=page, PageSize=100)
                batch = data.get("Instances", {}).get("Instance", [])
                items += batch
                if not batch or len(items) >= int(data.get("TotalCount", 0)):
                    break
                page += 1
            ms += parse(items, region)
        for m in ms:
            m.user = self.opt("user")
        local.annotate("aliyun", ms)
        return ms

    def power(self, external_id, action):
        name = {"start": "StartInstance", "stop": "StopInstance", "reboot": "RebootInstance"}[action]
        c = self.app.store.find_external(self.account.id, external_id)
        region = c.metadata.get("region", "") if c else ""
        self._call(name, region, InstanceId=external_id)
