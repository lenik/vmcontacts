# Copyright (C) 2026 Lenik <vmcontacts@bodz.net>
# SPDX-License-Identifier: AGPL-3.0-or-later

from __future__ import annotations

import importlib.util
import json
import os
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path

from vmc.app import App
from vmc import cloud
from vmc.model import Contact, Endpoint

_SPEC = importlib.util.spec_from_file_location(
    "vmcontacts_backend", Path(__file__).resolve().parents[1] / "backend" / "server.py"
)
backend = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(backend)


def _json(url, path, body=None, token="", method=None):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(
        url + path,
        data=data,
        method=method or ("GET" if body is None else "POST"),
        headers={"Content-Type": "application/json", **({"Authorization": "Bearer " + token} if token else {})},
    )
    with urllib.request.urlopen(req, timeout=5) as resp:
        return json.loads(resp.read())


class CloudTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        os.environ["DATA_DIR"] = str(self.root / "cloud")
        os.environ["CLOUD_USER"] = "bot"
        os.environ["CLOUD_PASSWORD"] = "bot-secret"
        os.environ["API_KEY"] = "test-key"
        os.environ["VMCONTACTS_VAULT"] = "memory"
        backend.STORE = backend.Store(Path(os.environ["DATA_DIR"]))
        self.httpd = backend.ThreadingHTTPServer(("127.0.0.1", 0), backend.Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.url = "http://127.0.0.1:%d" % self.httpd.server_address[1]
        self.app = App(self.root / "home")
        self.app.store.set_settings({
            "cloud_url": self.url,
            "cloud_key": self.app.vault.put("test-key"),
            "cloud_insecure": True,
        })

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        backend.STORE.close()
        backend.STORE = None
        self.app.close()
        self.tmp.cleanup()

    def test_health_and_auth(self):
        with urllib.request.urlopen(self.url + "/health", timeout=5) as resp:
            self.assertTrue(json.loads(resp.read())["ok"])
        req = urllib.request.Request(self.url + "/api/v1/library")
        with self.assertRaises(Exception):
            urllib.request.urlopen(req, timeout=5)

    def test_login_and_keys(self):
        login = _json(self.url, "/api/v1/login", {"username": "bot", "password": "bot-secret"})
        self.assertTrue(login["token"].startswith("vms_"))
        created = _json(self.url, "/api/v1/keys", {"name": "desk"}, token=login["token"])
        self.assertTrue(created["key"].startswith("vmc_"))
        lib = _json(self.url, "/api/v1/library", token=created["key"], method="GET")
        self.assertEqual(lib["library"]["format"], "vmcontacts")
        keys_with_api = urllib.request.Request(
            self.url + "/api/v1/keys",
            headers={"Authorization": "Bearer " + created["key"]},
        )
        with self.assertRaises(Exception):
            urllib.request.urlopen(keys_with_api, timeout=5)

    def test_users_are_isolated(self):
        login = _json(self.url, "/api/v1/login", {"username": "bot", "password": "bot-secret"})
        _json(self.url, "/api/v1/users", {"username": "ada", "password": "ada-secret"}, token=login["token"])
        ada = _json(self.url, "/api/v1/login", {"username": "ada", "password": "ada-secret"})
        _json(
            self.url,
            "/api/v1/contacts",
            {"name": "ada-box", "endpoints": [{"protocol": "ssh", "host": "ada.example"}]},
            token=ada["token"],
        )
        bot_lib = _json(self.url, "/api/v1/library", token=login["token"], method="GET")
        ada_lib = _json(self.url, "/api/v1/library", token=ada["token"], method="GET")
        self.assertFalse(any(c.get("name") == "ada-box" for c in bot_lib["library"]["contacts"]))
        self.assertTrue(any(c.get("name") == "ada-box" for c in ada_lib["library"]["contacts"]))

    def test_sync_roundtrip(self):
        self.app.store.save_contact(Contact(name="box", endpoints=[Endpoint("ssh", "example.com")]))
        steps = []
        first = cloud.sync(self.app, progress=lambda pct, msg: steps.append(pct))
        self.assertEqual(first["contacts"], 1)
        self.assertEqual(steps[0], 5)
        self.assertEqual(steps[-1], 100)
        self.assertTrue(all(steps[i] <= steps[i + 1] for i in range(len(steps) - 1)))
        other = App(self.root / "other")
        other.store.set_settings({
            "cloud_url": self.url,
            "cloud_key": other.vault.put("test-key"),
        })
        try:
            second = cloud.sync(other)
            self.assertEqual(second["contacts"], 1)
            self.assertEqual(next(iter(other.store.contacts.values())).name, "box")
        finally:
            other.close()

    def test_credentials_and_ssh_keys_are_per_user(self):
        login = _json(self.url, "/api/v1/login", {"username": "bot", "password": "bot-secret"})
        _json(self.url, "/api/v1/users", {"username": "ada", "password": "ada-secret"}, token=login["token"])
        ada = _json(self.url, "/api/v1/login", {"username": "ada", "password": "ada-secret"})
        saved = _json(
            self.url,
            "/api/v1/contacts",
            {
                "name": "secret-box",
                "endpoints": [{"protocol": "ssh", "host": "ada.example", "user": "ada", "credential": "ada-pass"}],
            },
            token=ada["token"],
        )
        self.assertEqual(saved["endpoints"][0]["credential"], "ada-pass")
        _json(
            self.url,
            "/api/v1/ssh-keys",
            {"name": "ada", "public": "ssh-ed25519 AAAA ada", "private": "PRIVATE ADA"},
            token=ada["token"],
        )
        bot_keys = _json(self.url, "/api/v1/ssh-keys", token=login["token"], method="GET")
        ada_keys = _json(self.url, "/api/v1/ssh-keys", token=ada["token"], method="GET")
        self.assertEqual(bot_keys["keys"], [])
        self.assertEqual(ada_keys["keys"][0]["name"], "ada")
        bot_lib = _json(self.url, "/api/v1/library", token=login["token"], method="GET")
        self.assertFalse(any(c.get("name") == "secret-box" for c in bot_lib["library"]["contacts"]))
        hist = _json(self.url, "/api/v1/history", token=ada["token"], method="GET")
        self.assertTrue(any(row["kind"] in ("import", "query") for row in hist["history"]))
        self.assertTrue(all("client_ip" in row and "app" in row for row in hist["history"]))

    def test_empty_sync_keeps_password(self):
        login = _json(self.url, "/api/v1/login", {"username": "bot", "password": "bot-secret"})
        saved = _json(
            self.url,
            "/api/v1/contacts",
            {"name": "box", "endpoints": [{"protocol": "ssh", "host": "h", "credential": "keep-me"}]},
            token=login["token"],
        )
        lib = _json(self.url, "/api/v1/library", token=login["token"], method="GET")["library"]
        for contact in lib["contacts"]:
            if contact["id"] == saved["id"]:
                contact["endpoints"][0]["credential"] = ""
        _json(self.url, "/api/v1/library", {"library": lib}, token=login["token"], method="PUT")
        again = _json(self.url, "/api/v1/contacts/" + saved["id"], token=login["token"], method="GET")
        self.assertEqual(again["endpoints"][0]["credential"], "keep-me")

    def test_web_index(self):
        index = Path(__file__).resolve().parents[1] / "web" / "dist" / "index.html"
        if not index.is_file():
            self.skipTest("web/dist is not built")
        with urllib.request.urlopen(self.url + "/", timeout=5) as resp:
            self.assertIn(b"vmcontacts", resp.read())
