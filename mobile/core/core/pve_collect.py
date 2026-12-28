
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

res = [r for r in pvesh("/cluster/resources", "--type", "vm", timeout=30) or [] if not r.get("template")]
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
