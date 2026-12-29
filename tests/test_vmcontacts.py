from __future__ import annotations

import io
import json
import os
import socket
import socketserver
import struct
import sys
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

os.environ["VMCONTACTS_VAULT"] = "memory"

from vmc import backup, importer, monitor, protocols, routes, validate  # noqa: E402
from vmc.app import App  # noqa: E402
from vmc.model import (OFFLINE, ONLINE, STOPPED, Contact, Endpoint, Group, Hop,  # noqa: E402
                       ProviderAccount, Route, StateSample, VmcError)
from vmc.providers import aliyun, aws, docker, openstack, proxmox  # noqa: E402
from vmc.search import search  # noqa: E402
from vmc.sftp import parse_ls, quote  # noqa: E402


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.app = App(self.dir / "home")
        self.store = self.app.store

    def tearDown(self):
        self.app.close()
        self.tmp.cleanup()

    def contact(self, name="box", host="example.com", **kw):
        proto = kw.pop("protocol", "ssh")
        port = kw.pop("port", 0)
        return self.store.save_contact(Contact(name=name, endpoints=[Endpoint(proto, host, port)], **kw))


class StoreTests(Base):
    def test_roundtrip(self):
        c = self.contact(tags=["prod"], metadata={"rack": "A1"})
        self.app.close()
        self.app = App(self.dir / "home")
        self.store = self.app.store
        got = self.store.contacts[c.id]
        self.assertEqual(got.metadata, {"rack": "A1"})
        self.assertEqual(got.primary.host, "example.com")

    def test_inheritance(self):
        top = self.store.save_group(Group(name="top", defaults={"user": "root", "monitor": False}))
        sub = self.store.save_group(Group(name="sub", parent=top.id))
        c = self.contact(group=sub.id)
        self.assertEqual(self.store.resolve(c, c.primary).user, "root")
        self.assertFalse(self.store.monitored(c))
        c.primary.user = "me"
        self.assertEqual(self.store.resolve(c, c.primary).user, "me")
        self.assertEqual(self.store.group_path(sub.id), "top/sub")
        top.parent = sub.id
        with self.assertRaises(VmcError):
            self.store.save_group(top)
        top.parent = ""
        self.store.delete_group(sub.id)
        self.assertEqual(c.group, top.id)

    def test_search(self):
        a = self.contact("alpha", tags=["prod"], state=OFFLINE)
        b = self.contact("beta", host="10.0.0.5", protocol="rdp", os="windows")
        self.assertEqual(search(self.store, "alp"), [a])
        self.assertEqual(search(self.store, "tag:prod state:down"), [a])
        self.assertEqual(search(self.store, "proto:rdp"), [b])
        self.assertEqual(search(self.store, "-tag:prod"), [b])
        self.assertEqual(search(self.store, "10.0.0"), [b])
        d = self.contact("deb", os="debian")
        self.assertEqual(search(self.store, "os:debian"), [d])
        self.assertIn(d, search(self.store, "os:linux"))

    def test_icons_and_credentials(self):
        img = self.dir / "x.png"
        img.write_bytes(b"png")
        ref = self.store.add_icon(str(img))
        self.assertEqual(ref, self.store.add_icon(str(img)))
        c = self.contact(icon=ref)
        c.primary.credential = self.app.vault.put("s3cret")
        self.store.save_contact(c)
        self.assertNotIn("s3cret", (self.store.root / "vmcontacts.db").read_bytes().decode("latin-1"))
        self.app.delete_contacts([c.id])
        self.assertIsNone(self.store.icon_path(ref))
        self.assertIsNone(self.app.vault.get(c.primary.credential))

    def test_history_retention(self):
        now = time.time()
        self.store.add_samples([StateSample("x", now - 3 * 86400 + i, ONLINE) for i in range(10)])
        self.store.add_samples([StateSample("x", now - 40 * 86400, ONLINE)])
        self.store.compact_samples(now, 30)
        self.assertLessEqual(len(self.store.samples("x")), 2)
        for i in range(5):
            self.store.add_log("x", "x", "e", "", now - i)
        self.store.prune_logs(now - 100, 3)
        self.assertEqual(len(self.store.logs()), 3)


class ProtocolTests(Base):
    def ctx(self, e, secret=None):
        p = protocols.get(e.protocol)
        h, port = p.target(e)
        return protocols.Context(e, h, port, {}, secret=secret, askpass=routes.askpass_env,
                                 title="t", original_host=h)

    def build(self, e, exe, secret=None):
        with mock.patch("shutil.which", side_effect=lambda n: f"/bin/{n}" if n == exe else None):
            return protocols.get(e.protocol).build(self.ctx(e, secret))

    def test_validation(self):
        for bad in ("-oProxyCommand=x", "a b", "", "host;rm"):
            with self.assertRaises(VmcError):
                validate.host(bad)
        self.assertEqual(validate.host("[::1]"), "::1")
        self.assertEqual(validate.parse_target("rdp://me@host:3390"), ("rdp", "me", "host", 3390))
        with self.assertRaises(VmcError):
            validate.user("-oX")

    def test_ssh(self):
        l = self.build(Endpoint("ssh", "h", 2222, "me", credential="r"), "ssh", "pw")
        self.assertEqual(l.argv[-2:], ["--", "h"])
        self.assertIn("User=me", l.argv)
        self.assertNotIn("pw", " ".join(l.argv))
        self.assertEqual(l.env["VMCONTACTS_ASKPASS_REF"], "r")
        self.assertTrue(l.terminal)

    def test_rdp(self):
        l = self.build(Endpoint("rdp", "h", user="me"), "xfreerdp", "pw")
        self.assertIn("/v:h:3389", l.argv)
        self.assertEqual(l.stdin, b"pw\n")
        l = self.build(Endpoint("rdp", "h", user="me"), "rdesktop", "pw")
        self.assertEqual(l.argv[-1], "h:3389")
        self.assertNotIn("pw", l.argv)

    def test_vnc_and_others(self):
        self.assertEqual(self.build(Endpoint("vnc", "h", 5901), "vncviewer").argv[-1], "h::5901")
        l = self.build(Endpoint("tigervnc", "h", options={"quality": "high"}), "xtigervncviewer")
        self.assertIn("-QualityLevel=9", l.argv)
        self.assertEqual(self.build(Endpoint("spice", "h"), "remote-viewer").argv[-1], "spice://h:5900")
        l = self.build(Endpoint("docker", "h", options={"container": "web"}), "ssh")
        self.assertEqual(l.argv[-1], "docker exec -it web /bin/sh")
        l = self.build(Endpoint("web", options={"url": "https://h:8443/x"}), "xdg-open")
        self.assertEqual(l.argv[-1], "https://h:8443/x")
        l = self.build(Endpoint("custom", "h", 9, options={"command": "tool {host}:{port}"}), "tool")
        self.assertEqual(l.argv, ["tool", "h:9"])

    def test_missing_client(self):
        with mock.patch("shutil.which", return_value=None):
            with self.assertRaises(VmcError):
                protocols.get("rdp").client({})

    def test_quick_connect(self):
        with mock.patch.object(self.app.sessions, "connect") as conn:
            self.app.sessions.quick_connect("vnc://me@host:5901")
            e = conn.call_args[0][0].primary
            self.assertEqual((e.protocol, e.user, e.host, e.port), ("vnc", "me", "host", 5901))

    def test_session_logging(self):
        c = self.contact(protocol="custom")
        c.primary.options["command"] = f"{sys.executable} -c pass"
        s = self.app.sessions.connect(c)
        self.assertTrue(s.done.wait(10))
        logs = self.store.logs(c.id)
        self.assertEqual(len(logs), 1)
        self.assertEqual(logs[0].status, 0)
        self.assertGreater(c.last_used, 0)
        self.store.set_settings({"log_connections": False})
        self.app.sessions.connect(c).done.wait(10)
        self.assertEqual(len(self.store.logs(c.id)), 1)


class _Server(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = True


def serve(handler):
    srv = _Server(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


class Banner(socketserver.BaseRequestHandler):
    def handle(self):
        self.request.sendall(b"SSH-2.0-test\r\n")
        try:
            while self.request.recv(1024):
                pass
        except OSError:
            pass


class HTTPProxy(socketserver.BaseRequestHandler):
    def handle(self):
        head = b""
        while not head.endswith(b"\r\n\r\n"):
            head += self.request.recv(1)
        target = head.split()[1].decode()
        h, p = target.rsplit(":", 1)
        up = socket.create_connection((h, int(p)))
        self.request.sendall(b"HTTP/1.1 200 OK\r\n\r\n")
        routes.relay(self.request, up)


class SOCKSProxy(socketserver.BaseRequestHandler):
    def handle(self):
        s = self.request
        _v, n = routes._recv_exact(s, 2)
        methods = routes._recv_exact(s, n)
        if 2 in methods:
            s.sendall(b"\x05\x02")
            routes._recv_exact(s, 1)
            u = routes._recv_exact(s, routes._recv_exact(s, 1)[0])
            pw = routes._recv_exact(s, routes._recv_exact(s, 1)[0])
            s.sendall(b"\x01\x00" if (u, pw) == (b"u", b"p") else b"\x01\x01")
        else:
            s.sendall(b"\x05\x00")
        _v, _c, _r, atyp = routes._recv_exact(s, 4)
        if atyp == 1:
            h = socket.inet_ntoa(routes._recv_exact(s, 4))
        else:
            h = routes._recv_exact(s, routes._recv_exact(s, 1)[0]).decode()
        p = struct.unpack("!H", routes._recv_exact(s, 2))[0]
        up = socket.create_connection((h, p))
        s.sendall(b"\x05\x00\x00\x01" + b"\x00" * 6)
        routes.relay(s, up)


class RouteTests(Base):
    def setUp(self):
        super().setUp()
        self.servers = [serve(Banner), serve(HTTPProxy), serve(SOCKSProxy)]
        self.banner, self.http, self.socks = [s.server_address[1] for s in self.servers]

    def tearDown(self):
        for s in self.servers:
            s.shutdown()
            s.server_close()
        super().tearDown()

    def test_proxy_chain(self):
        ref = self.app.vault.put("p")
        hops = [Hop("http", "127.0.0.1", self.http), Hop("socks5", "127.0.0.1", self.socks, "u", ref)]
        t = self.app.router.open(hops, ("localhost", self.banner))
        try:
            self.assertEqual(t.host, "127.0.0.1")
            with socket.create_connection((t.host, t.port), 5) as s:
                self.assertTrue(s.recv(64).startswith(b"SSH-"))
        finally:
            t.close()
        with self.assertRaises(OSError):
            socket.create_connection((t.host, t.port), 1)

    def test_ssh_options(self):
        opts, _c = self.app.router.ssh_options([Hop("ssh", "a", 22, "me"), Hop("ssh", "b", 2200)])
        self.assertEqual(opts, ["-J", "me@a:22,b:2200"])
        opts, cleanup = self.app.router.ssh_options([Hop("http", "127.0.0.1", self.http)])
        self.assertTrue(opts[1].startswith("ProxyCommand="))
        import shlex
        import subprocess

        cmd = shlex.split(opts[1][len("ProxyCommand="):].replace("%h", "127.0.0.1").replace("%p", str(self.banner)))
        p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        try:
            self.assertTrue(p.stdout.readline().startswith(b"SSH-"))
        finally:
            p.stdin.close()
            p.wait(10)
            p.stdout.close()
            for fn in cleanup:
                fn()

    def test_gui_protocol_uses_forwarder(self):
        r = self.store.save("routes", Route(name="r", hops=[Hop("socks5", "127.0.0.1", self.socks)]))
        c = self.contact(host="127.0.0.1", protocol="custom", port=self.banner)
        c.primary.route = r.id
        c.primary.options["command"] = f"{sys.executable} -c pass {{host}} {{port}}"
        _e, _p, _h, launch = self.app.sessions.prepare(c)
        try:
            self.assertNotEqual(launch.argv[-1], str(self.banner))
        finally:
            for fn in launch.cleanup:
                fn()

    def test_probe(self):
        c = self.contact(host="127.0.0.1", port=self.banner)
        mon = self.app.monitor
        mon.settings["probe"] = "banner"
        st, _l = self.app.worker.submit(mon.probe(c)).result(10)
        self.assertEqual(st, ONLINE)
        r = self.store.save("routes", Route(name="r", hops=[Hop("http", "127.0.0.1", self.http)]))
        c.primary.route = r.id
        st, _l = self.app.worker.submit(mon.probe(c)).result(10)
        self.assertEqual(st, ONLINE)
        dead = socket.socket()
        dead.bind(("127.0.0.1", 0))
        port = dead.getsockname()[1]
        dead.close()
        d = self.contact("dead", host="127.0.0.1", port=port)
        st, _l = self.app.worker.submit(mon.probe(d)).result(10)
        self.assertEqual(st, OFFLINE)


class MonitorTests(Base):
    def test_adaptive_interval(self):
        c = self.contact()
        mon = self.app.monitor
        hidden = mon.interval(c)
        mon.set_visible([c.id])
        self.assertLess(mon.interval(c), hidden)
        mon.fails[c.id] = 3
        self.assertGreater(mon.interval(c), 60)

    def test_alerts(self):
        c = self.contact(state=ONLINE)
        got = []
        self.app.bus.subscribe("state.alert", lambda t, p: got.append(p))
        mon = self.app.monitor
        mon._record(c, OFFLINE, 0)
        mon._flush()
        self.assertEqual(got[0]["changes"][0][1], ONLINE)
        self.assertEqual(self.store.samples(c.id)[0].state, OFFLINE)

    def test_uptime(self):
        s = [StateSample("x", 0, ONLINE), StateSample("x", 30, OFFLINE)]
        self.assertAlmostEqual(monitor.uptime(s, 40), 0.75)


class ProviderTests(Base):
    def test_distro(self):
        from vmc.distro import DISTROS, identify
        self.assertGreaterEqual(len(DISTROS), 100)
        from vmc.distro import from_os_release
        self.assertEqual(identify("debian-13-trixie"), "debian")
        self.assertEqual(identify("Red Hat Enterprise Linux"), "redhat")
        self.assertEqual(identify("opensuse-leap-15.6"), "opensuse-leap")
        self.assertEqual(identify("Windows"), "windows")
        self.assertEqual(identify("Alibaba Cloud Linux"), "alinux")
        self.assertEqual(identify("debian_11_7_x64_20G_alibase_20230613.vhd"), "debian")
        self.assertEqual(identify("bookworm"), "debian")
        self.assertEqual(from_os_release(
            'Linux\nPRETTY_NAME="Debian GNU/Linux 13 (trixie)"\nNAME="Debian GNU/Linux"\nID=debian\n'
        ), ("debian", "Debian GNU/Linux 13 (trixie)"))
        self.assertEqual(from_os_release("ID=rhel\nPRETTY_NAME=\"Red Hat Enterprise Linux 9.4\"\n")[0], "redhat")

    def test_aws(self):
        ms = aws.parse({"Reservations": [{"Instances": [{
            "InstanceId": "i-1", "State": {"Name": "running"}, "PublicIpAddress": "1.2.3.4",
            "PrivateIpAddress": "10.0.0.1", "PlatformDetails": "Windows",
            "Tags": [{"Key": "Name", "Value": "web"}, {"Key": "env", "Value": "prod"}]}]}]})
        m = ms[0]
        self.assertEqual((m.name, m.os, m.state, m.public, m.private), ("web", "windows", ONLINE, "1.2.3.4", "10.0.0.1"))
        self.assertEqual(m.tags, ["env=prod"])
        linux = aws.parse({"Reservations": [{"Instances": [{
            "InstanceId": "i-2", "State": {"Name": "running"}, "ImageId": "ami-1",
            "ImageName": "debian-13-amd64-20250101", "PrivateIpAddress": "10.0.0.2"}]}]})[0]
        self.assertEqual((linux.os, linux.metadata["image"]), ("debian", "debian-13-amd64-20250101"))
        multi = aws.parse({"Reservations": [{"Instances": [{
            "InstanceId": "i-3", "State": {"Name": "running"}, "PublicIpAddress": "1.1.1.1",
            "PrivateIpAddress": "10.0.0.3",
            "NetworkInterfaces": [{"PrivateIpAddress": "10.0.0.3",
                                   "PrivateIpAddresses": [
                                       {"PrivateIpAddress": "10.0.0.3", "Association": {"PublicIp": "1.1.1.1"}},
                                       {"PrivateIpAddress": "10.0.0.4", "Association": {"PublicIp": "8.8.8.8"}}]}]}]}]})[0]
        self.assertEqual(multi.metadata["public_ips"], "1.1.1.1,8.8.8.8")
        self.assertEqual(multi.metadata["private_ips"], "10.0.0.3,10.0.0.4")
        self.assertEqual(multi.metadata["ips"], "1.1.1.1,8.8.8.8,10.0.0.3,10.0.0.4")
        self.assertEqual(linux.metadata["image_id"], "ami-1")

    def test_aws_fill_images(self):
        acc = ProviderAccount(name="a", kind="aws", options={"region": "ap-northeast-2"})
        p = aws.AWS(acc, self.app)
        machines = aws.parse({"Reservations": [{"Instances": [{
            "InstanceId": "i-9", "State": {"Name": "running"}, "ImageId": "ami-0c0c0c0c",
            "PrivateIpAddress": "10.0.0.9"}]}]}, "ap-northeast-2")
        images = {
            "ami-0c0c0c0c": {"ImageId": "ami-0c0c0c0c", "Name": "sss",
                             "Description": "[Copied ami-0a0a0a0a from ap-southeast-1] sss",
                             "PlatformDetails": "Linux/UNIX"},
            "ami-0a0a0a0a": {"ImageId": "ami-0a0a0a0a", "Name": "debian-13-amd64-20250101",
                             "Description": "Debian", "PlatformDetails": "Linux/UNIX"},
        }

        def call(op, region="", **params):
            if op != "describe_images":
                raise AssertionError(op)
            return {"Images": [images[i] for i in params.get("ImageIds", []) if i in images]}

        with mock.patch.object(p, "_call", side_effect=call):
            p._fill_images(machines, "ap-northeast-2")
        self.assertEqual(machines[0].os, "debian")
        self.assertEqual(machines[0].metadata["image_origin"], "debian-13-amd64-20250101")

    def test_aliyun(self):
        ms = aliyun.parse([{"InstanceId": "i-a", "InstanceName": "a", "Status": "Stopped", "OSType": "linux",
                            "PublicIpAddress": {"IpAddress": []}, "EipAddress": {"IpAddress": "5.6.7.8"},
                            "VpcAttributes": {"PrivateIpAddress": {"IpAddress": ["172.16.0.2"]}}}])
        self.assertEqual((ms[0].state, ms[0].public, ms[0].private), (STOPPED, "5.6.7.8", "172.16.0.2"))
        multi = aliyun.parse([{"InstanceId": "i-b", "InstanceName": "b", "Status": "Running", "OSType": "linux",
                               "PublicIpAddress": {"IpAddress": ["1.2.3.4", "1.2.3.5"]},
                               "EipAddress": {"IpAddress": "9.9.9.9"},
                               "VpcAttributes": {"PrivateIpAddress": {"IpAddress": ["172.16.0.2", "172.16.0.3"]}}}])[0]
        self.assertEqual((multi.public, multi.private), ("1.2.3.4", "172.16.0.2"))
        self.assertEqual(multi.metadata["public_ips"], "1.2.3.4,1.2.3.5,9.9.9.9")
        self.assertEqual(multi.metadata["private_ips"], "172.16.0.2,172.16.0.3")

    def test_gcp(self):
        from vmc.providers import gcp

        ms = gcp.parse([{"id": "42", "name": "g1", "status": "TERMINATED",
                         "zone": "https://x/zones/asia-northeast1-b", "machineType": "https://x/e2-micro",
                         "labels": {"goog-x": "1", "env": "dev"},
                         "disks": [{"licenses": ["https://x/debian-13"]}],
                         "networkInterfaces": [{"networkIP": "10.0.0.2",
                                                "accessConfigs": [{"natIP": "8.8.8.8"}]}]}], "proj")
        m = ms[0]
        self.assertEqual((m.name, m.state, m.public, m.private, m.os), ("g1", STOPPED, "8.8.8.8", "10.0.0.2", "debian"))
        self.assertEqual((m.metadata["region"], m.tags), ("asia-northeast1", ["env=dev"]))
        multi = gcp.parse([{"id": "43", "name": "g2", "status": "RUNNING",
                            "networkInterfaces": [
                                {"networkIP": "10.0.0.2", "accessConfigs": [{"natIP": "8.8.8.8"}]},
                                {"networkIP": "10.0.0.3", "accessConfigs": [{"natIP": "1.1.1.1"}]}]}])[0]
        self.assertEqual(multi.metadata["public_ips"], "8.8.8.8,1.1.1.1")
        self.assertEqual(multi.metadata["private_ips"], "10.0.0.2,10.0.0.3")

    def test_wireguard(self):
        import ipaddress
        from vmc.providers import wireguard

        links = [{"ifname": "wg0", "linkinfo": {"info_kind": "wireguard"}},
                 {"ifname": "awg0", "linkinfo": {"info_kind": "amneziawg"}}, {"ifname": "eth0"}]
        routes = [{"dst": "10.8.0.0/24", "dev": "wg0"}, {"dst": "10.9.0.0/24", "dev": "awg0"},
                  {"dst": "10.255.0.2", "dev": "wg0"}, {"dst": "0.0.0.0/1", "dev": "wg0"},
                  {"dst": "default", "dev": "wg0"}, {"dst": "192.168.1.0/24", "dev": "eth0"}]
        devs, nets = wireguard.networks(links, routes)
        self.assertEqual(sorted(devs), ["awg0", "wg0"])
        self.assertEqual(len(nets), 3)
        hosts = wireguard.parse_hosts("10.255.0.2 a.255\n10.8.0.1 lo.1\n10.8.0.2 a.1\n10.9.0.2 a.2\n"
                                      "10.8.0.3 b\n192.168.1.5 lan\n8.8.4.4 a # public\n")
        peers = wireguard.find_peers(hosts, nets, {ipaddress.ip_address("10.8.0.1")})
        groups = wireguard.group_peers(peers)
        self.assertEqual([p.name for p in groups["a"]], ["a.1", "a.2", "a.255"])
        self.assertEqual(sorted(groups), ["a", "b"])
        p = wireguard.WireGuard(ProviderAccount(name="wg", kind="wireguard", options={"user": "me"}), self.app)
        with mock.patch.object(p, "_hosts", return_value=hosts), \
                mock.patch.object(p, "_peers", return_value=(devs, peers)), \
                mock.patch.object(wireguard, "ssh_settings",
                                  side_effect=lambda h: ("root" if h == "b" else "me", 22)), \
                mock.patch.object(wireguard, "reachable", side_effect=lambda ip, port: ip == "10.9.0.2"), \
                mock.patch.object(wireguard, "remote_os",
                                  side_effect=lambda host, user="", port=22, users=None: (
                                      ("debian", "Debian GNU/Linux 13 (trixie)") if host == "a.2" else ("", ""))), \
                mock.patch.object(wireguard.getpass, "getuser", return_value="me"):
            ms = {m.name: m for m in p.discover()}
        self.assertEqual((ms["a"].hostname, ms["a"].state, ms["a"].user), ("a.2", ONLINE, "me"))
        self.assertEqual(ms["a"].metadata["public_ip"], "8.8.4.4")
        self.assertEqual(ms["b"].user, "root")
        self.assertEqual((ms["a"].os, ms["a"].metadata.get("os_release")),
                         ("debian", "Debian GNU/Linux 13 (trixie)"))

    def test_refresh_os(self):
        named = self.store.save_contact(Contact(name="debian-buster", os="linux",
                                                endpoints=[Endpoint("ssh", "buster.example")]))
        host = self.store.save_contact(Contact(name="s1", os="linux",
                                               endpoints=[Endpoint("ssh", "s1", 9022, "lenik")]))
        with mock.patch.object(importer, "remote_os",
                               return_value=("debian", "Debian GNU/Linux 13 (trixie)")) as probed:
            n = importer.refresh_os(self.app)
        self.assertEqual(n, 2)
        self.assertEqual(self.store.contacts[named.id].os, "debian")
        self.assertEqual(self.store.contacts[host.id].os, "debian")
        self.assertEqual(self.store.contacts[host.id].metadata.get("os_release"),
                         "Debian GNU/Linux 13 (trixie)")
        probed.assert_called_once()

    def test_openstack(self):
        ms = openstack.parse([{"ID": "s1", "Name": "os", "Status": "ACTIVE",
                               "Networks": {"net": ["192.168.0.4", "8.8.8.8"]}, "Image": "ubuntu"}])
        self.assertEqual((ms[0].public, ms[0].private, ms[0].state, ms[0].os), ("8.8.8.8", "192.168.0.4", ONLINE, "ubuntu"))

    def test_proxmox(self):
        acc = ProviderAccount(name="pve", kind="proxmox")
        p = proxmox.Proxmox(acc, self.app)
        data = {
            "/cluster/resources?type=vm": [{"type": "qemu", "node": "n1", "vmid": 100, "name": "vm",
                                            "status": "running", "maxcpu": 2, "maxmem": 1 << 30, "tags": "a;b"}],
            "/nodes/n1/qemu/100/config": {"ostype": "win11", "agent": "1"},
            "/nodes/n1/qemu/100/agent/network-get-interfaces": {"result": [
                {"name": "eth0", "ip-addresses": [{"ip-address-type": "ipv4", "ip-address": "10.1.1.1"}]}]},
        }
        with mock.patch.object(p, "_call", side_effect=lambda path, *a, **k: data.get(path)):
            m = p.discover()[0]
            self.assertEqual((m.external_id, m.os, m.private, m.tags), ("qemu/n1/100", "windows", "10.1.1.1", ["a", "b"]))
        data["/cluster/resources?type=vm"].append(
            {"type": "qemu", "node": "n1", "vmid": 900, "name": "tpl-winxp", "status": "stopped", "template": 1})
        data["/nodes/n1/qemu/900/config"] = {"ostype": "wxp"}
        with mock.patch.object(p, "_call", side_effect=lambda path, *a, **k: data.get(path)):
            found = {m.external_id: m for m in p.discover()}
        self.assertTrue(found["qemu/n1/900"].template)
        self.assertEqual(found["qemu/n1/900"].os, "windows")
        with mock.patch.object(p, "_call") as call:
            p.power(m.external_id, "stop")
            call.assert_called_with("/nodes/n1/qemu/100/status/shutdown", "POST")

    def test_proxmox_ssh(self):
        self.assertTrue(proxmox.agent_enabled({"agent": "enabled=1,fstrim_cloned_disks=1"}))
        self.assertFalse(proxmox.agent_enabled({"agent": "0"}))
        host = self.contact("pve", host="pve.example", port=9022)
        acc = ProviderAccount(name="p", kind="proxmox", options={"host": host.id, "sudo": True})
        p = proxmox.Proxmox(acc, self.app)
        res = {"type": "qemu", "node": "n", "vmid": 1, "name": "a", "status": "running"}
        data = {"neigh": {"bc:24:11:00:00:01": "10.0.0.7"}, "items": [
            {"resource": res, "config": {"net0": "virtio=BC:24:11:00:00:01,bridge=vmbr0", "ostype": "win11"}},
            {"resource": dict(res, type="lxc", vmid=2, name="b"), "config": {"net0": "name=eth0,ip=10.0.0.8/24"}},
        ]}
        with mock.patch.object(self.app.sessions, "run_ssh", return_value=json.dumps(data)) as run:
            ms = p.discover()
            again = p.discover()
        self.assertEqual(run.call_args[0][1][:2], ["sudo", "-n"])
        self.assertEqual((ms[0].private, ms[0].os), ("10.0.0.7", "windows"))
        self.assertEqual(self.store.routes[ms[0].route].hops[0].port, 9022)
        self.assertEqual(ms[0].route, again[0].route)
        self.assertEqual(ms[1].extra[0]["options"]["command"], "sudo pct enter 2")
        importer.apply(self.app, acc, ms)
        importer.apply(self.app, acc, again)
        self.assertEqual(len(self.store.find_external(acc.id, "lxc/n/2").endpoints), 2)

    def test_proxmox_prefers_api(self):
        host = self.contact("pve", host="pve.example", port=9022)
        acc = ProviderAccount(name="p", kind="proxmox", credential=self.app.vault.put("s3cret"),
                              options={"host": host.id, "url": "https://pve.example:8006", "token_id": "u@pve!t"})
        p = proxmox.Proxmox(acc, self.app)
        data = {"/cluster/resources?type=vm": [{"type": "lxc", "node": "n", "vmid": 103, "name": "c",
                                                "status": "running"}],
                "/nodes/n/lxc/103/config": {"net0": "name=eth0,ip=10.0.0.3/24"}}
        with mock.patch.object(p, "_api", side_effect=lambda path, *a, **k: data.get(path)), \
                mock.patch.object(self.app.sessions, "run_ssh") as run:
            m = p.discover()[0]
            run.assert_not_called()
        self.assertEqual(m.private, "10.0.0.3")
        self.assertTrue(m.route)
        self.assertEqual(m.extra[0]["options"]["command"], "pct enter 103")
        with mock.patch.object(p, "_api", side_effect=proxmox.ApiUnavailable("down")), \
                mock.patch.object(self.app.sessions, "run_ssh", return_value="[]") as run:
            self.assertEqual(p.status(), {})
            run.assert_called_once()

    def test_proxmox_portmap(self):
        self.assertEqual(proxmox.portmap(106)[3389], 23106)
        self.assertEqual(proxmox.portmap(1000), {})
        host = self.contact("pve", host="127.0.0.1", port=9022)
        acc = self.store.save("accounts", ProviderAccount(name="p", kind="proxmox",
                                                          options={"host": host.id, "portmap": True}))
        p = proxmox.Proxmox(acc, self.app)
        data = {"neigh": {}, "items": [{"resource": {"type": "qemu", "node": "n", "vmid": 106, "name": "w",
                                                     "status": "running"},
                                        "config": {"ostype": "win10", "ipconfig0": "ip=10.99.0.106/24"}}]}
        with mock.patch.object(self.app.sessions, "run_ssh", return_value=json.dumps(data)):
            ms = p.discover()
        importer.apply(self.app, acc, ms)
        c = self.store.find_external(acc.id, "qemu/n/106")
        e = c.primary
        self.assertEqual((e.protocol, e.host, e.port, e.route), ("rdp", "127.0.0.1", 23106, "direct"))
        self.assertEqual((c.endpoints[1].protocol, c.endpoints[1].port), ("ssh", 22106))
        with mock.patch("vmc.sessions.reachable", return_value=True):
            self.assertEqual(self.app.sessions.endpoint(c, e).port, 23106)
        with mock.patch("vmc.sessions.reachable", return_value=False):
            alt = self.app.sessions.endpoint(c, e)
        self.assertEqual((alt.host, alt.port, alt.route), ("10.99.0.106", 0, ms[0].route))
        acc.address = "private"
        importer.apply(self.app, acc, ms)
        self.assertEqual((c.primary.host, c.primary.route), ("10.99.0.106", ms[0].route))

    def test_proxmox_vnc(self):
        self.store.set_settings({"kdp_enabled": True, "kdp_login": "lenik"})
        host = self.contact("pve", host="127.0.0.1", port=9022)
        acc = self.store.save("accounts", ProviderAccount(name="p", kind="proxmox",
                                                          options={"host": host.id, "portmap": True, "vnc": True}))
        p = proxmox.Proxmox(acc, self.app)
        data = {"neigh": {}, "items": [{"resource": {"type": "qemu", "node": "n", "vmid": 101, "name": "l",
                                                     "status": "running"},
                                        "config": {"ostype": "l26", "ipconfig0": "ip=10.99.0.101/24"}}]}
        with mock.patch.object(self.app.sessions, "run_ssh", return_value=json.dumps(data)):
            ms = p.discover()
        importer.apply(self.app, acc, ms)
        importer.apply(self.app, acc, ms)
        c = self.store.find_external(acc.id, "qemu/n/101")
        vnc = [e for e in c.endpoints if e.protocol == "tigervnc"]
        self.assertEqual(len(vnc), 1)
        self.assertEqual((vnc[0].port, vnc[0].user, vnc[0].credential), (25101, "lenik", "kdp:101"))
        self.assertEqual(protocols.vnc_passwd("password").hex(), "dbd83cfd727a1458")

    def test_kdp_defaults(self):
        fake = self.dir / "kdp"
        fake.write_text('#!/bin/sh\necho "$@"\n')
        fake.chmod(0o755)
        self.store.set_settings({"kdp_enabled": True, "kdp_command": str(fake),
                                 "kdp_passphrase": self.app.vault.put("pw")})
        acc = self.store.save("accounts", ProviderAccount(name="p", kind="proxmox"))
        p = proxmox.Proxmox(acc, self.app)
        m = p._machine({"type": "qemu", "node": "n", "vmid": 106, "status": "running"}, {"ostype": "win10"}, "10.0.0.6")
        importer.apply(self.app, acc, [m])
        c = self.store.find_external(acc.id, m.external_id)
        self.assertEqual((c.primary.user, c.primary.credential), ("bot", "kdp:106"))
        self.assertEqual(self.app.password(c), "generate -c -u bot -p default -P pw -- 106")
        self.assertNotIn("kdp:106", self.app.credential_refs())
        exported = backup.export_data(self.store)
        self.assertEqual(exported["settings"]["kdp_passphrase"], "")
        self.assertEqual(exported["contacts"][0]["endpoints"][0]["credential"], "kdp:106")
        c.primary.credential = self.app.vault.put("mine")
        importer.apply(self.app, acc, [m])
        self.assertEqual(self.app.password(c), "mine")

        dacc = self.store.save("accounts", ProviderAccount(name="d", kind="docker", options={"images": True}))
        d = docker.Docker(dacc, self.app)
        outs = {"ps": json.dumps({"ID": "abc", "Names": "web", "Image": "myimg:1.2", "State": "running"}),
                "images": json.dumps({"ID": "c8766482c843", "Repository": "<none>", "Tag": "<none>"})}
        with mock.patch.object(d, "_run", side_effect=lambda *a: outs[a[0]]):
            importer.apply(self.app, dacc, d.discover())
        web = self.store.find_external(dacc.id, "container:web")
        self.assertEqual(web.primary.credential, "")
        self.assertTrue(self.app.password(web).endswith("-- myimg:1.2"))
        img = self.store.find_external(dacc.id, "image:c8766482c843")
        self.assertTrue(self.app.password(img).endswith("-- c8766482c843"))

    def test_docker(self):
        host = self.contact("dh", host="dock.example")
        acc = ProviderAccount(name="d", kind="docker", options={"host": host.id, "images": True})
        p = docker.Docker(acc, self.app)
        outs = {
            "ps": json.dumps({"ID": "abc", "Names": "web", "Image": "nginx", "State": "running"}) + "\n",
            "images": json.dumps({"ID": "i1", "Repository": "nginx", "Tag": "latest", "Size": "1MB"}) + "\n",
        }
        with mock.patch.object(self.app.sessions, "run_ssh", side_effect=lambda c, cmd, timeout=0: outs[cmd[1]]):
            ms = p.discover()
        self.assertEqual(ms[0].options["container"], "web")
        self.assertEqual(ms[0].private, "dock.example")
        self.assertTrue(ms[1].template)
        importer.apply(self.app, acc, ms)
        c = self.store.find_external(acc.id, "container:web")
        self.assertEqual(c.primary.protocol, "docker")

    def test_reconcile(self):
        acc = self.store.save("accounts", ProviderAccount(name="a", kind="aws", address="private"))
        from vmc.providers import Machine

        m1 = Machine("1", "one", state=ONLINE, public="1.1.1.1", private="10.0.0.1", tags=["t"], metadata={"k": "v"})
        m2 = Machine("2", "two", state=ONLINE, private="10.0.0.2")
        r = importer.apply(self.app, acc, [m1, m2])
        self.assertEqual(r.added, 2)
        c = self.store.find_external(acc.id, "1")
        self.assertEqual(c.primary.host, "10.0.0.1")
        c.name = "mine"
        c.tags = ["custom"]
        m1b = Machine("1", "renamed", state=ONLINE, private="10.0.0.9", tags=["t"], metadata={"k": "w"})
        r = importer.apply(self.app, acc, [m1b])
        self.assertEqual((r.updated, r.stale), (1, 1))
        self.assertEqual(c.name, "mine")
        self.assertEqual(c.primary.host, "10.0.0.9")
        self.assertEqual(c.metadata["k"], "w")
        self.assertEqual(c.tags, ["custom"])
        importer.apply(self.app, acc, [m1b])
        self.assertEqual(c.tags, ["custom"])
        self.assertTrue(self.store.find_external(acc.id, "2").stale)


class BackupTests(Base):
    def test_json(self):
        g = self.store.ensure_group("a/b")
        c = self.contact(group=g)
        c.primary.credential = self.app.vault.put("x")
        path = str(self.dir / "b.json")
        backup.export_file(self.store, path)
        other = App(self.dir / "other")
        try:
            self.assertEqual(backup.import_file(other.store, path), 1)
            got = other.store.contacts[c.id]
            self.assertEqual(other.store.group_path(got.group), "a/b")
            self.assertEqual(got.primary.credential, "")
        finally:
            other.close()

    def test_ssh_config(self):
        cfg = self.dir / "config"
        cfg.write_text("Host *\n  User x\nHost bastion\n  HostName b.example\n  User ops\n"
                       "Host db\n  HostName 10.0.0.3\n  Port 2200\n  ProxyJump bastion\n")
        self.assertEqual(backup.import_ssh_config(self.store, str(cfg)), 2)
        db = self.store.find_contact("db")
        self.assertEqual(db.primary.port, 2200)
        hop = self.store.routes[db.primary.route].hops[0]
        self.assertEqual((hop.host, hop.user), ("b.example", "ops"))
        self.assertEqual(backup.import_ssh_config(self.store, str(cfg)), 0)

    def test_remmina(self):
        d = self.dir / "remmina"
        d.mkdir()
        (d / "a.remmina").write_text("[remmina]\nname=win\nprotocol=RDP\nserver=w.example:3390\n"
                                     "username=admin\ngroup=Office\n")
        self.assertEqual(backup.import_remmina(self.store, str(d)), 1)
        c = self.store.find_contact("win")
        self.assertEqual((c.os, c.primary.port, self.store.group_path(c.group)), ("windows", 3390, "Office"))

    def test_sftp_parse(self):
        out = ("sftp> ls -la /\ndrwxr-xr-x    2 u g 4096 Dec  1 10:00 /etc\n"
               "-rw-r--r--    1 u g  12 Dec  1 10:00 /my file\n")
        es = parse_ls(out)
        self.assertEqual([(e.name, e.is_dir) for e in es], [("etc", True), ("my file", False)])
        self.assertEqual(quote('a"b'), '"a\\"b"')


class ThemeTests(Base):
    def test_discover(self):
        from vmc import themes

        root = self.dir / "themes"
        for tid, bg in (("dark-country-china", "#101010"), ("light-may", "#fafafa")):
            d = root / tid / "gtk-3.0"
            d.mkdir(parents=True)
            (root / tid / "index.theme").write_text("[Desktop Entry]\nName=X\nComment=Vibe Themes — X\n")
            (d / "gtk.css").write_text(f"@define-color theme_bg_color {bg};\n")
        (root / "Adwaita").mkdir()
        with mock.patch.dict(os.environ, {"VMCONTACTS_THEMES": str(root)}):
            found = themes.discover()
            self.assertEqual([(t.id, t.group, t.dark) for t in found],
                             [("light-may", "Festival", False), ("dark-country-china", "Country", True)])
            self.assertIsNone(themes.find("../x"))


class ExtrasTests(Base):
    def test_metadata(self):
        from vmc import metadata

        self.assertEqual(metadata.label("memory_mb"), "Memory")
        self.assertEqual(metadata.key_for("Memory"), "memory_mb")
        self.assertEqual(metadata.label("my_prop"), "My prop")
        self.assertEqual(metadata.decode("memory_mb", "16384"), "16 GB")
        self.assertEqual(metadata.decode("type", "lxc"), "LXC container")
        self.assertEqual(metadata.decode("ports", "0.0.0.0:8080->80/tcp, [::]:8080->80/tcp"), "8080 → 80/TCP")
        self.assertEqual(metadata.decode("enabled", "true"), "Yes")
        self.assertEqual(metadata.decode("x", '["a", "b"]'), "a, b")

    def test_group_structure(self):
        top = self.store.save_group(Group(name="top", kind="site", tags=["prod"], metadata={"region": "eu"},
                                          defaults={"identity": "~/.ssh/k"}))
        b = self.store.save_group(Group(name="b", parent=top.id, order=0))
        a = self.store.save_group(Group(name="a", parent=top.id, order=1, tags=["web"]))
        self.assertEqual([g.id for g in self.store.children(top.id)], [b.id, a.id])
        c = self.contact(group=a.id)
        self.assertEqual(self.store.inherited_tags(a.id), ["prod", "web"])
        self.assertEqual(self.store.resolve(c, c.primary).options["identity"], "~/.ssh/k")
        self.assertEqual(search(self.store, "tag:prod meta.region:eu"), [c])

    def test_terminal(self):
        self.assertEqual(protocols.terminal_command("/usr/bin/kitty"), ["/usr/bin/kitty"])
        self.assertEqual(protocols.terminal_command("terminator"), ["terminator", "-u", "-x"])
        with mock.patch.dict(os.environ, {"TERMINAL": sys.executable}):
            self.assertEqual(protocols.desktop_terminal(), sys.executable)

    def test_sftp_entry(self):
        e = parse_ls("lrwxrwxrwx    ? root     root            7 Dec 17 12:22 /bin\n")[0]
        self.assertTrue(e.link)
        self.assertEqual((e.owner, e.mode), ("root", "lrwxrwxrwx"))
        self.assertGreater(e.time, 0)


class CLITests(Base):
    def test_cli(self):
        import vmcontacts

        self.contact("cli-box")
        home = str(self.store.root)
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = vmcontacts.main(["vmcontacts", "--home", home, "list", "--json"])
        os.environ.pop("VMCONTACTS_HOME", None)
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(buf.getvalue())[0]["name"], "cli-box")


class GeoTests(Base):
    def test_prefer_ip(self):
        from vmc import geoip

        c = Contact(name="cn", metadata={"public_ip": "8.8.4.4"},
                    endpoints=[Endpoint("ssh", "cn"), Endpoint("web", "cn", options={"url": "https://cn:8006/x"})])
        with mock.patch.object(geoip, "lookup", return_value={"code": "CN", "country": "China", "ip": "8.8.4.4"}):
            self.assertTrue(geoip.update(c))
        self.assertEqual(geoip.public_ip(c), "8.8.4.4")
        dual = Contact(name="kr1", metadata={"public_ip": "3.37.84.51", "public_ips": "3.37.84.51,3.39.77.104"})
        self.assertEqual(geoip.public_ip_text(dual), "3.37.84.51, 3.39.77.104")
        wg = self.contact("kr1", host="kr1.4", public_ip="3.37.84.51",
                          metadata={"public_ip": "3.37.84.51"})
        cloud = self.contact("ss-kr1", host="kr1", public_ip="3.37.84.51",
                             metadata={"public_ip": "3.37.84.51",
                                       "public_ips": "3.37.84.51,3.39.77.104"})
        self.assertGreaterEqual(geoip.share_public_ips(self.store), 1)
        self.assertEqual(geoip.public_ip_text(self.store.contacts[wg.id]),
                         "3.37.84.51, 3.39.77.104")
        self.assertEqual(geoip.public_ip_text(self.store.contacts[cloud.id]),
                         "3.37.84.51, 3.39.77.104")
        multi = self.contact("m")
        multi.metadata = {"ips": "8.8.8.8,10.0.0.2", "public_ip": "8.8.8.8", "private_ip": "10.0.0.2"}
        self.store.save_contact(multi)
        self.assertEqual(geoip.contact_ips(multi), ["8.8.8.8", "10.0.0.2"])
        self.assertEqual([c.name for c in search(self.store, "ip:10.0.0.2")], ["m"])
        self.assertTrue(geoip.prefers_ip(c))
        e = geoip.apply_preference(c, self.store.resolve(c, c.endpoints[1]))
        self.assertEqual(e.options["url"], "https://8.8.4.4:8006/x")
        self.assertEqual(c.endpoints[1].options["url"], "https://cn:8006/x")
        c.prefer_ip = False
        e = geoip.apply_preference(c, self.store.resolve(c, c.endpoints[1]))
        self.assertEqual(e.options["url"], "https://cn:8006/x")
        other = Contact(name="kr", geo={"code": "KR", "ip": "8.8.8.8"})
        self.assertFalse(geoip.prefers_ip(other))
        self.store.save_contact(c)
        self.assertEqual([x.name for x in search(self.store, "country:cn ip:8.8.4")], ["cn"])

    def test_root_access(self):
        c = self.contact()
        e, _p, _h, launch = self.app.sessions.prepare(c, 0, True)
        self.assertIn("sudo -i", launch.argv[-1])
        self.assertIn("-t", launch.argv)
        self.assertNotIn("sudo", c.primary.options)
        r = self.contact("win", protocol="rdp", port=23106)
        r.primary.options["alt_host"] = "alt"
        with mock.patch("vmc.sessions.reachable", return_value=True):
            self.assertEqual(self.app.sessions.endpoint(r, r.primary).host, "alt")

    def test_cloud_local(self):
        from vmc.providers import local

        ms = aws.parse({"Reservations": [{"Instances": [{
            "InstanceId": "i-2", "State": {"Name": "running"},
            "NetworkInterfaces": [{"NetworkInterfaceId": "eni-1", "PrivateIpAddresses": [
                {"Association": {"PublicIp": "8.8.8.8"}}]}]}]}]})
        self.assertEqual(ms[0].public, "8.8.8.8")
        root = self.dir / "cfg" / "chaddr"
        (root / "profile").mkdir(parents=True)
        (root / "chaddr.conf").write_text(json.dumps({"aws_access_key_id": "k", "aws_secret_access_key": "s"}))
        (root / "profile" / "kr").write_text("description: d\nfrom: resolve\nresolve: 4.kr\nfrom: ec2 nic\n"
                                             "nic: eni-1\ntype: aws elastic ip\nregion: kr1\n")
        with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.dir / "cfg"), "CHADDR_PROFILE_DIR": ""}), \
                mock.patch.object(local, "resolve", side_effect=lambda h: "8.8.8.8" if h in ("kr", "4.kr") else ""):
            self.assertEqual(local.chaddr_config()["aws_access_key_id"], "k")
            self.assertEqual(local.regions("aws", "", ""), ["ap-northeast-2"])
            local.annotate("aws", ms)
        self.assertEqual((ms[0].address("auto"), ms[0].description), ("kr", "d"))
        self.assertEqual(aliyun.sign({"a": "1"}, "s"), aliyun.sign({"a": "1"}, "s"))


class PlatTests(unittest.TestCase):
    def test_paths(self):
        from vmc import plat

        self.assertEqual(plat.exe_name(r"C:\Program Files\ssh.exe"), "ssh")
        self.assertTrue(plat.hosts_file().endswith("hosts"))
        with mock.patch.object(plat, "WINDOWS", True):
            self.assertEqual(plat.local_path(r"C:\Users\a\file"), "C:/Users/a/file")
        with mock.patch.object(plat, "WINDOWS", True), mock.patch.dict(os.environ, {"APPDATA": str(Path("/app")),
                                                                      "XDG_DATA_HOME": ""},
                                                                      clear=False):
            self.assertEqual(plat.data_home(), Path("/app"))

    def test_terminal_sentinels(self):
        from vmc import plat, protocols

        with mock.patch.object(plat, "WINDOWS", True), mock.patch.object(plat, "MACOS", False):
            self.assertEqual(protocols.terminal_prefix({}), [protocols.CONSOLE])
        with mock.patch.object(plat, "WINDOWS", False), mock.patch.object(plat, "MACOS", True), \
                mock.patch.dict(os.environ, {"TERMINAL": ""}, clear=False):
            self.assertEqual(protocols.terminal_prefix({}), [protocols.MAC_TERMINAL])


if __name__ == "__main__":
    unittest.main()
