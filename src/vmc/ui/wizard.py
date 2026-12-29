# Copyright (C) 2026 Lenik <vmcontacts@bodz.net>
# SPDX-License-Identifier: AGPL-3.0-or-later

from __future__ import annotations

import wx

from .. import importer, protocols, providers
from ..i18n import _
from ..model import ProviderAccount
from . import icons
from .common import (STATE_COLORS, Choice, Form, IconChoice, OptionForm, SecretField, background, dialog_buttons,
                     checkbox, error, group_choice, group_items, guarded, os_label, proto_choice, proto_label, state_label)
from .editor import ManagerDialog


def address_items():
    return [("auto", _("Automatic")), ("public", _("Public")), ("private", _("Private"))]


def protocol_items():
    return [("", _("Automatic"))] + [(p.id, proto_label(p)) for p in protocols.REGISTRY.values()]


class AccountDialog(wx.Dialog):
    def __init__(self, parent, app, account: ProviderAccount):
        super().__init__(parent, title=_("Provider account"), style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.account = ProviderAccount.from_dict(account.to_dict())
        a = self.account
        root = wx.BoxSizer(wx.VERTICAL)
        form = Form(self)
        self.kind = form.row(_("Provider"), IconChoice(self, [(k, c.label, icons.bitmap(icons.PROVIDER.get(k, "cloud"))) for k, c in providers.REGISTRY.items()], a.kind or "aws"))
        if a.kind:
            self.kind.Disable()
        self.name = form.text(_("Name"), a.name)
        root.Add(form, 0, wx.EXPAND | wx.ALL, 12)
        self.opts = OptionForm(self, app.store)
        root.Add(self.opts, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 12)
        form2 = Form(self)
        self.secret_label = wx.StaticText(self, label=_("Secret"))
        self.secret_label.SetMinSize((130, -1))
        self.secret = SecretField(self, app.vault, a.credential)
        form2.Add(self.secret_label, 0, wx.ALIGN_CENTER_VERTICAL)
        form2.Add(self.secret, 1, wx.EXPAND)
        self.group = form2.row(_("Target group"), group_choice(self, app.store, group_items(app.store), a.group))
        self.address = form2.row(_("Address"), Choice(self, address_items(), a.address))
        self.protocol = form2.row(_("Protocol"), proto_choice(self, protocol_items(), a.protocol))
        self.auto = form2.row(_("Automatic sync"), checkbox(self), _("Refresh imported machines"))
        self.auto.SetValue(a.auto_sync)
        root.Add(form2, 0, wx.EXPAND | wx.ALL, 12)
        dialog_buttons(self, root)
        self.SetSizer(root)
        self.kind.Bind(wx.EVT_COMBOBOX, lambda e: self._kind({}))
        self._kind(a.options)
        guarded(self, self._ok)

    def _kind(self, values) -> None:
        cls = providers.get(self.kind.get())
        self.name.SetHint(cls.label)
        self.opts.build(cls.options, values)
        self.secret_label.SetLabel(_(cls.secret_label) if cls.secret_label else "")
        self.secret_label.Show(bool(cls.secret_label))
        self.secret.Show(bool(cls.secret_label))
        self.Fit()
        self.SetSize((max(520, self.GetSize().width), self.GetSize().height))

    def _ok(self) -> None:
        a = self.account
        a.kind = self.kind.get()
        cls = providers.get(a.kind)
        a.name = self.name.GetValue().strip() or cls.label
        a.options = self.opts.values()
        a.credential = self.secret.commit() if cls.secret_label else ""
        a.group = self.group.get()
        a.address = self.address.get()
        a.protocol = self.protocol.get()
        a.auto_sync = self.auto.GetValue()


class ImportDialog(wx.Dialog):
    """Discovers machines from a provider account and imports the chosen ones."""

    def __init__(self, parent, app, account: ProviderAccount):
        super().__init__(parent, title=_("Import from {name}").format(name=account.name), size=(820, 540),
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.app = app
        self.account = ProviderAccount.from_dict(account.to_dict())
        self.machines: list = []
        self.result = None
        root = wx.BoxSizer(wx.VERTICAL)
        top = wx.BoxSizer(wx.HORIZONTAL)
        self.group = group_choice(self, app.store, group_items(app.store), account.group)
        self.address = Choice(self, address_items(), account.address)
        self.protocol = proto_choice(self, protocol_items(), account.protocol)
        for label, ctrl in ((_("Target group"), self.group), (_("Address"), self.address), (_("Protocol"), self.protocol)):
            top.Add(wx.StaticText(self, label=label), 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 4)
            top.Add(ctrl, 1, wx.RIGHT, 10)
        root.Add(top, 0, wx.EXPAND | wx.ALL, 10)
        self.list = wx.ListCtrl(self, style=wx.LC_REPORT)
        self.list.EnableCheckBoxes(True)
        self.images = icons.ImageSet(16)
        self.list.AssignImageList(self.images.list, wx.IMAGE_LIST_SMALL)
        for i, (label, w) in enumerate(((_("Name"), 220), (_("State"), 90), (_("OS"), 90),
                                        (_("Public"), 140), (_("Private"), 140), (_("Imported"), 80))):
            self.list.InsertColumn(i, label, width=w)
        root.Add(self.list, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, 10)
        self.status = wx.StaticText(self, label=_("Discovering machines..."))
        root.Add(self.status, 0, wx.ALL, 10)
        row = wx.BoxSizer(wx.HORIZONTAL)
        for label, name, fn in ((_("Select all"), "select-all", lambda: self._check(True)),
                                (_("Select none"), "x", lambda: self._check(False)),
                                (_("Reload"), "refresh", self._load)):
            row.Add(icons.button(self, label, name, fn), 0, wx.RIGHT, 6)
        row.AddStretchSpacer()
        row.Add(icons.decorate(wx.Button(self, wx.ID_CANCEL, _("Cancel")), "x"), 0, wx.RIGHT, 6)
        self.ok = icons.decorate(wx.Button(self, wx.ID_OK, _("Import")), "download")
        row.Add(self.ok)
        root.Add(row, 0, wx.EXPAND | wx.ALL, 10)
        self.SetSizer(root)
        from .common import escape_closes
        escape_closes(self)
        guarded(self, self._ok)
        self._load()

    def _check(self, on: bool) -> None:
        for i in range(self.list.GetItemCount()):
            self.list.CheckItem(i, on)

    def _load(self) -> None:
        self.ok.Disable()
        self.status.SetLabel(_("Discovering machines..."))
        acc = self.account
        background(self.app, lambda: importer.discover(self.app, acc), self._loaded, self._failed)

    def _failed(self, exc) -> None:
        if self:
            self.status.SetLabel(str(exc))
            self.Layout()

    def _loaded(self, machines) -> None:
        if not self:
            return
        self.machines = machines
        self.list.DeleteAllItems()
        existing = {c.external_id for c in self.app.store.contacts.values() if c.provider == self.account.id}
        for i, m in enumerate(machines):
            self.list.InsertItem(i, m.name, self.images.get(m.os or "server", STATE_COLORS.get(m.state)))
            for col, v in enumerate((state_label(m.state), os_label(m.os), m.public, m.private,
                                     _("Yes") if m.external_id in existing else ""), start=1):
                self.list.SetItem(i, col, v)
            self.list.CheckItem(i, True)
        self.status.SetLabel(_("Found {n} machines.").format(n=len(machines)))
        self.ok.Enable()

    def _ok(self) -> None:
        a = self.account
        a.group, a.address, a.protocol = self.group.get(), self.address.get(), self.protocol.get()
        chosen = {m.external_id for i, m in enumerate(self.machines) if self.list.IsItemChecked(i)}
        self.app.store.save("accounts", a)
        self.result = importer.apply(self.app, a, self.machines, chosen)
        self.app.worker.run(importer.refresh_os, self.app, None, True)


class AccountsDialog(ManagerDialog):
    def __init__(self, parent, app):
        super().__init__(parent, _("Provider accounts"),
                         extra=((_("Import..."), "download", self._import), (_("Sync"), "refresh", self._sync)))
        self.app = app
        self.fill()

    def load(self):
        return sorted(self.app.store.accounts.values(), key=lambda a: a.name.lower())

    def icon(self, a):
        return icons.PROVIDER.get(a.kind, "cloud")

    def label(self, a):
        cls = providers.REGISTRY.get(a.kind)
        n = sum(1 for c in self.app.store.contacts.values() if c.provider == a.id)
        return f"{a.name}  —  {cls.label if cls else a.kind}  ({n})"

    def edit(self, a):
        with AccountDialog(self, self.app, a or ProviderAccount()) as d:
            if d.ShowModal() == wx.ID_OK:
                before = self.app.credential_refs()
                self.app.store.save("accounts", d.account)
                self.app.gc_credentials(before)
                if a is None:
                    run_import(self, self.app, d.account)

    def remove(self, a):
        before = self.app.credential_refs()
        self.app.store.delete_account(a.id)
        self.app.gc_credentials(before)
        self.app.bus.publish("contacts.changed")

    def _import(self):
        a = self.current()
        if a:
            run_import(self, self.app, a)
            self.fill()

    def _sync(self):
        a = self.current()
        if a:
            sync_account(self, self.app, a)


def report(parent, r) -> None:
    wx.MessageBox(_("Imported {added}, updated {updated}, stale {stale}.").format(
        added=r.added, updated=r.updated, stale=r.stale), "vmcontacts", wx.OK | wx.ICON_INFORMATION, parent)


def run_import(parent, app, account) -> None:
    with ImportDialog(parent, app, account) as d:
        if d.ShowModal() == wx.ID_OK and d.result:
            report(parent, d.result)


def sync_account(parent, app, account) -> None:
    def done(r):
        if parent:
            report(parent, r)

    def fail(e):
        if parent:
            error(parent, e)

    background(app, lambda: importer.sync(app, account), done, fail)


def new_import(parent, app) -> None:
    accounts = sorted(app.store.accounts.values(), key=lambda a: a.name.lower())
    labels = [a.name for a in accounts] + [_("New provider account...")]
    idx = len(accounts)
    if accounts:
        with wx.SingleChoiceDialog(parent, _("Choose a provider account"), _("Import"), labels) as d:
            if d.ShowModal() != wx.ID_OK:
                return
            idx = d.GetSelection()
    if idx < len(accounts):
        run_import(parent, app, accounts[idx])
        return
    with AccountDialog(parent, app, ProviderAccount()) as d:
        if d.ShowModal() != wx.ID_OK:
            return
        acc = d.account
    app.store.save("accounts", acc)
    run_import(parent, app, acc)
