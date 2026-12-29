# Copyright (C) 2026 Lenik <vmcontacts@bodz.net>
# SPDX-License-Identifier: AGPL-3.0-or-later

from __future__ import annotations

import wx

from .. import protocols
from ..i18n import N_, _
from . import icons
from .common import Choice, Form, SecretField, checkbox, dialog_buttons, guarded, proto_label, spin

PAGES = (
    (N_("General"), (
        ("terminal", N_("Terminal command"), "str"),
        ("tray", N_("Tray icon"), "bool", N_("Show tray icon")),
        ("ssh_multiplex", N_("SSH multiplex"), "bool", N_("Reuse SSH connections")),
        ("geoip", N_("GeoIP"), "bool", N_("Detect regions with GeoIP")),
        ("geoip_online", N_("Online GeoIP"), "bool", N_("Use online GeoIP lookup")),
    )),
    (N_("Monitoring"), (
        ("monitor", N_("Monitoring"), "bool", N_("Enable monitoring")),
        ("probe", N_("Probe method"), ("tcp", "banner", "icmp")),
        ("interval", N_("Visible interval (s)"), "int"),
        ("hidden_interval", N_("Hidden interval (s)"), "int"),
        ("max_backoff", N_("Maximum backoff (s)"), "int"),
        ("timeout", N_("Probe timeout (s)"), "int"),
        ("concurrency", N_("Concurrent probes"), "int"),
        ("per_route", N_("Concurrent probes per route"), "int"),
        ("provider_interval", N_("Provider interval (s)"), "int"),
        ("alerts", N_("Alerts"), "bool", N_("Notify on state changes")),
        ("history_days", N_("History retention (days)"), "int"),
    )),
    (N_("Passwords"), (
        ("kdp_enabled", N_("kdp"), "bool", N_("Derive default passwords with kdp")),
        ("kdp_command", N_("kdp command"), "str"),
        ("kdp_user", N_("kdp user"), "str"),
        ("kdp_passphrase", N_("kdp passphrase"), "secret"),
        ("kdp_master", N_("kdp master password"), "secret"),
        ("kdp_profile", N_("kdp profile"), "str"),
        ("kdp_login", N_("Login user for derived passwords"), "str"),
    )),
    (N_("Logging"), (
        ("log_connections", N_("Logging"), "bool", N_("Log connections")),
        ("log_days", N_("Log retention (days)"), "int"),
        ("log_max", N_("Maximum log entries"), "int"),
    )),
    (N_("Cloud"), (
        ("cloud_url", N_("Cloud URL"), "str"),
        ("cloud_key", N_("API key"), "secret"),
        ("cloud_insecure", N_("Self-signed"), "bool", N_("Allow self-signed cloud certificates")),
    )),
)


class SettingsDialog(wx.Dialog):
    def __init__(self, parent, app):
        super().__init__(parent, title=_("Settings"), size=(580, 600),
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.app = app
        s = app.store.settings()
        self.fields = {}
        root = wx.BoxSizer(wx.VERTICAL)
        nb = icons.notebook(self, ("settings", "activity", "key", "history", "cloud", "apps"))
        for title, fields in PAGES:
            page = wx.ScrolledWindow(nb, style=wx.VSCROLL)
            page.SetScrollRate(0, 16)
            form = Form(page)
            for item in fields:
                key, label, kind = item[:3]
                hint = item[3] if len(item) > 3 else ""
                v = s[key]
                if kind == "bool":
                    ctrl = checkbox(page)
                    ctrl.SetValue(bool(v))
                elif kind == "int":
                    ctrl = spin(page, 1, 1000000, int(v))
                elif kind == "secret":
                    ctrl = SecretField(page, app.vault, v)
                elif isinstance(kind, tuple):
                    ctrl = Choice(page, [(k, k) for k in kind], v)
                else:
                    ctrl = wx.TextCtrl(page, value=str(v))
                if key == "terminal":
                    ctrl.SetHint(_("Automatic, or e.g. kitty"))
                form.row(_(label), ctrl, _(hint) if hint else "")
                self.fields[key] = ctrl
            ps = wx.BoxSizer(wx.VERTICAL)
            ps.Add(form, 1, wx.EXPAND | wx.ALL, 10)
            page.SetSizer(ps)
            icons.page(nb, page, _(title))
        page = wx.Panel(nb)
        form = Form(page)
        self.clients = {}
        for p in protocols.REGISTRY.values():
            if p.clients and p.id != "docker":
                t = form.text(proto_label(p), s["clients"].get(p.id, ""))
                t.SetHint(" / ".join(p.clients))
                self.clients[p.id] = t
        ps = wx.BoxSizer(wx.VERTICAL)
        ps.Add(form, 1, wx.EXPAND | wx.ALL, 10)
        page.SetSizer(ps)
        icons.page(nb, page, _("Clients"))
        root.Add(nb, 1, wx.EXPAND | wx.ALL, 8)
        dialog_buttons(self, root)
        self.SetSizer(root)
        guarded(self, self._ok)

    def _ok(self) -> None:
        vals = {}
        for k, ctrl in self.fields.items():
            if isinstance(ctrl, SecretField):
                vals[k] = ctrl.commit()
                continue
            v = ctrl.get() if isinstance(ctrl, Choice) else ctrl.GetValue()
            vals[k] = v.strip() if isinstance(v, str) else v
        vals["clients"] = {k: t.GetValue().strip() for k, t in self.clients.items() if t.GetValue().strip()}
        before = self.app.credential_refs()
        self.app.store.set_settings(vals)
        self.app.gc_credentials(before)
