# Copyright (C) 2026 Lenik <vmcontacts@bodz.net>
# SPDX-License-Identifier: AGPL-3.0-or-later

from __future__ import annotations

import copy

import wx

from .. import geoip, protocols, routes
from .. import validate as V
from ..i18n import N_, _
from ..model import GROUP_KINDS, GROUP_SORTS, OS_TYPES, Contact, Endpoint, Group, Hop, PortForward, Route, VmcError
from ..sessions import check_forward
from . import icons
from .common import (Choice, Form, IconChoice, OptionForm, SecretField, confirm, dialog_buttons, error,
                     checkbox, escape_closes, group_choice, group_items, guarded, hop_label, os_choice, os_label, proto_choice,
                     proto_label, route_items)
from .widgets import PALETTE, MetadataTable, TagInput, known_tags

GROUP_LABELS = {
    "folder": N_("Folder"), "site": N_("Site"), "datacenter": N_("Data center"), "rack": N_("Rack"),
    "cluster": N_("Cluster"), "cloud": N_("Cloud"), "network": N_("Network"), "environment": N_("Environment"),
    "project": N_("Project"), "team": N_("Team"), "service": N_("Service"),
}
SORT_LABELS = {"": N_("Default"), "name": N_("Name"), "state": N_("State"), "os": N_("OS"),
               "last_used": N_("Last used"), "latency": N_("Latency")}


def group_kind_label(kind: str) -> str:
    return _(GROUP_LABELS.get(kind, kind))


def parse_tags(text: str) -> list:
    out = []
    for t in text.split(","):
        t = t.strip()
        if t and t not in out:
            out.append(t)
    return out


def parse_port(text: str) -> int:
    text = text.strip()
    return V.port(text) if text else 0


def monitor_items() -> list:
    return [(None, _("Inherit from group")), (True, _("On")), (False, _("Off"))]


class IconChooser(wx.Dialog):
    def __init__(self, parent, store_icons, ref: str, os_name: str):
        super().__init__(parent, title=_("Choose an icon"), size=(560, 460),
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.ref = ref
        root = wx.BoxSizer(wx.VERTICAL)
        self.list = wx.ListCtrl(self, style=wx.LC_ICON | wx.LC_SINGLE_SEL | wx.LC_AUTOARRANGE)
        il = wx.ImageList(48, 48)
        self.refs = [""] + [f"builtin:{n}" for n in store_icons.builtin]
        for ref_ in self.refs:
            il.Add(store_icons.bitmap(ref_, os_name, 48))
        self.list.AssignImageList(il, wx.IMAGE_LIST_NORMAL)
        for i, ref_ in enumerate(self.refs):
            self.list.InsertItem(i, ref_[8:] if ref_ else _("Automatic"), i)
            if ref_ == ref:
                self.list.Select(i)
                self.list.Focus(i)
        self.list.Bind(wx.EVT_LIST_ITEM_ACTIVATED, lambda e: (self._ok(), self.EndModal(wx.ID_OK)))
        root.Add(self.list, 1, wx.EXPAND | wx.ALL, 8)
        dialog_buttons(self, root)
        self.SetSizer(root)
        guarded(self, self._ok)

    def _ok(self) -> None:
        i = self.list.GetFirstSelected()
        if i >= 0:
            self.ref = self.refs[i]


class IconPicker(wx.Panel):
    def __init__(self, parent, store_icons, ref: str, os_fn):
        super().__init__(parent)
        self.icons = store_icons
        self.ref = ref
        self.os_fn = os_fn
        s = wx.BoxSizer(wx.HORIZONTAL)
        self.preview = wx.StaticBitmap(self, bitmap=store_icons.bitmap(ref, os_fn(), 48))
        self.preview.Bind(wx.EVT_LEFT_DOWN, lambda e: self._pick())
        self.preview.SetCursor(wx.Cursor(wx.CURSOR_HAND))
        self.label = wx.StaticText(self)
        s.Add(self.preview, 0, wx.RIGHT, 8)
        s.Add(self.label, 1, wx.ALIGN_CENTER_VERTICAL)
        s.Add(icons.button(self, _("Choose..."), "apps", self._pick), 0, wx.ALIGN_CENTER_VERTICAL | wx.LEFT, 6)
        s.Add(icons.button(self, _("Browse..."), "photo-plus", self._browse), 0, wx.ALIGN_CENTER_VERTICAL | wx.LEFT, 6)
        self.SetSizer(s)
        self.update()

    def update(self) -> None:
        self.preview.SetBitmap(self.icons.bitmap(self.ref, self.os_fn(), 48))
        if not self.ref:
            self.label.SetLabel(_("Automatic"))
        elif self.ref.startswith("builtin:"):
            self.label.SetLabel(self.ref[8:])
        else:
            self.label.SetLabel(_("Custom image"))
        self.Layout()

    def _pick(self) -> None:
        with IconChooser(self, self.icons, self.ref, self.os_fn()) as d:
            if d.ShowModal() == wx.ID_OK:
                self.ref = d.ref
                self.update()

    def _browse(self) -> None:
        wild = _("Images") + "|*.png;*.jpg;*.jpeg;*.svg;*.gif;*.bmp;*.ico;*.webp"
        with wx.FileDialog(self, _("Choose an icon"), wildcard=wild, style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST) as d:
            if d.ShowModal() != wx.ID_OK:
                return
            try:
                ref = self.icons.store.add_icon(d.GetPath())
            except (VmcError, OSError) as e:
                error(self, e)
                return
        self.ref = ref
        self.update()


class IconList(wx.ListCtrl):
    """Single-column list with an icon per row."""

    def __init__(self, parent, on_activate):
        super().__init__(parent, style=wx.LC_REPORT | wx.LC_NO_HEADER | wx.LC_SINGLE_SEL)
        self.images = icons.ImageSet(18)
        self.AssignImageList(self.images.list, wx.IMAGE_LIST_SMALL)
        self.InsertColumn(0, "", width=400)
        self.Bind(wx.EVT_LIST_ITEM_ACTIVATED, lambda e: on_activate())
        self.Bind(wx.EVT_SIZE, self._size)

    def _size(self, e) -> None:
        e.Skip()
        self.SetColumnWidth(0, max(100, self.GetClientSize().width - 2))

    def fill(self, rows, sel: int = -1) -> None:
        self.DeleteAllItems()
        for i, (name, text) in enumerate(rows):
            self.InsertItem(i, text, self.images.get(name))
        if 0 <= sel < len(rows):
            self.Select(sel)
            self.Focus(sel)

    def GetSelection(self) -> int:
        return self.GetFirstSelected()


class EndpointDialog(wx.Dialog):
    def __init__(self, parent, app, endpoint: Endpoint):
        super().__init__(parent, title=_("Endpoint"), style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.app = app
        self.ep = copy.deepcopy(endpoint)
        root = wx.BoxSizer(wx.VERTICAL)
        form = Form(self)
        self.proto = form.row(_("Protocol"), proto_choice(self, [(p.id, proto_label(p)) for p in protocols.REGISTRY.values()], self.ep.protocol))
        self.label = form.text(_("Label"), self.ep.label)
        self.host = form.text(_("Host"), self.ep.host)
        self.port = form.text(_("Port"), self.ep.port or "")
        self.user = form.text(_("User"), self.ep.user)
        self.user.SetHint(_("Inherit from group"))
        self.secret = form.row(_("Password"), SecretField(self, app.vault, self.ep.credential))
        self.route = form.row(_("Route"), Choice(self, route_items(app.store), self.ep.route))
        root.Add(form, 0, wx.EXPAND | wx.ALL, 12)
        self.opts = OptionForm(self, app.store)
        root.Add(self.opts, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, 12)
        self.missing = wx.StaticText(self)
        self.missing.SetForegroundColour(wx.Colour("#c0392b"))
        root.Add(self.missing, 0, wx.LEFT | wx.RIGHT | wx.TOP, 12)
        dialog_buttons(self, root)
        self.SetSizer(root)
        self.proto.Bind(wx.EVT_COMBOBOX, lambda e: self._proto({}))
        self._proto(self.ep.options)
        guarded(self, self._ok)

    def _proto(self, values) -> None:
        p = protocols.get(self.proto.get())
        self.port.SetHint(str(p.default_port or ""))
        self.opts.build(p.options, values)
        ok = p.available(self.app.store.settings())
        self.missing.SetLabel("" if ok else _("Client not found: {name}").format(name=" / ".join(p.clients)))
        self.Fit()
        self.SetSize((max(520, self.GetSize().width), self.GetSize().height))

    def _ok(self) -> None:
        e = self.ep
        e.protocol = self.proto.get()
        e.label = self.label.GetValue().strip()
        e.host = self.host.GetValue().strip()
        e.port = parse_port(self.port.GetValue())
        e.user = V.user(self.user.GetValue())
        e.route = self.route.get()
        kept = {k: e.options[k] for k in ("provider_extra", "fallback", "image", "account") if k in e.options}
        e.options = {**kept, **self.opts.values()}
        protocols.get(e.protocol).target(e)
        e.credential = self.secret.commit()


class ContactDialog(wx.Dialog):
    def __init__(self, parent, app, store_icons, contact: Contact):
        super().__init__(parent, title=_("Contact"), size=(760, 660),
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.app = app
        self.contact = Contact.from_dict(contact.to_dict())
        c = self.contact
        root = wx.BoxSizer(wx.VERTICAL)
        nb = icons.notebook(self, ("id", "plug", "table"))

        page = wx.Panel(nb)
        form = Form(page)
        self.name = form.text(_("Name"), c.name)
        self.os = form.row(_("OS"), os_choice(page, [(o, os_label(o)) for o in OS_TYPES], c.os))
        self.icon = form.row(_("Icon"), IconPicker(page, store_icons, c.icon, self.os.get))
        self.os.Bind(wx.EVT_COMBOBOX, lambda e: self.icon.update())
        self.group = form.row(_("Group"), group_choice(page, app.store, group_items(app.store), c.group))
        self.tags = form.row(_("Tags"), TagInput(page, c.tags, known_tags(app.store)))
        self.desc = form.text(_("Description"), c.description, wx.TE_MULTILINE)
        form.AddGrowableRow(form.GetEffectiveRowsCount() - 1, 1)
        self.public_ip = form.text(_("Public IP"), c.public_ip)
        self.public_ip.SetHint(geoip.public_ip(c) or _("Detected automatically"))
        self._ips = geoip.contact_ips(c)
        self.default_ip = None
        if len(self._ips) > 1:
            current = ""
            if c.primary and c.primary.host in self._ips:
                current = c.primary.host
            current = current or c.public_ip or self._ips[0]
            items = [(ip, ip) for ip in self._ips]
            self.default_ip = form.row(_("Default IP"), Choice(page, items, current))
        auto = _("Automatic ({state})").format(state=_("On") if (c.geo or {}).get("code") == "CN" else _("Off"))
        self.prefer_ip = form.row(_("Prefer IP address"), Choice(page, [(None, auto), (True, _("On")),
                                                                        (False, _("Off"))], c.prefer_ip))
        self.monitor = form.row(_("Monitoring"), Choice(page, monitor_items(), c.monitor))
        flags = wx.BoxSizer(wx.HORIZONTAL)
        self.fav = checkbox(page, _("Favorite"))
        self.fav.SetValue(c.favorite)
        self.tmpl = checkbox(page, _("Template"))
        self.tmpl.SetValue(c.template)
        flags.Add(self.fav, 0, wx.RIGHT, 16)
        flags.Add(self.tmpl)
        form.row("", flags)
        ps = wx.BoxSizer(wx.VERTICAL)
        ps.Add(form, 1, wx.EXPAND | wx.ALL, 10)
        page.SetSizer(ps)
        icons.page(nb, page, _("General"))

        page = wx.Panel(nb)
        ps = wx.BoxSizer(wx.VERTICAL)
        self.eps = IconList(page, self._edit_ep)
        ps.Add(self.eps, 1, wx.EXPAND | wx.ALL, 10)
        row = wx.BoxSizer(wx.HORIZONTAL)
        for label, name, fn in ((_("Add"), "plus", self._add_ep), (_("Edit"), "edit", self._edit_ep),
                                (_("Remove"), "trash", self._del_ep), (_("Make primary"), "star", self._primary)):
            row.Add(icons.button(page, label, name, fn), 0, wx.RIGHT, 6)
        ps.Add(row, 0, wx.LEFT | wx.BOTTOM, 10)
        page.SetSizer(ps)
        icons.page(nb, page, _("Endpoints"))
        self._fill_eps()

        page = wx.Panel(nb)
        ps = wx.BoxSizer(wx.VERTICAL)
        self.meta = MetadataTable(page, c.metadata, app.store.inherited_metadata(c.group))
        ps.Add(self.meta, 1, wx.EXPAND | wx.ALL, 10)
        page.SetSizer(ps)
        icons.page(nb, page, _("Metadata"))

        root.Add(nb, 1, wx.EXPAND | wx.ALL, 8)
        dialog_buttons(self, root)
        self.SetSizer(root)
        guarded(self, self._ok)
        self.name.SetFocus()

    def _fill_eps(self, sel: int = 0) -> None:
        rows = []
        for e in self.contact.endpoints:
            p = protocols.REGISTRY.get(e.protocol)
            text = p.describe(e) if p else e.protocol
            rows.append((icons.PROTOCOL.get(e.protocol, "plug"), f"{e.label}: {text}" if e.label else text))
        self.eps.fill(rows, min(sel, len(rows) - 1))

    def _add_ep(self) -> None:
        host = self.contact.primary.host if self.contact.primary else ""
        proto = protocols.default_for_os(self.os.get()) if not self.contact.endpoints else "vnc"
        with EndpointDialog(self, self.app, Endpoint(proto, host)) as d:
            if d.ShowModal() == wx.ID_OK:
                self.contact.endpoints.append(d.ep)
                self._fill_eps(len(self.contact.endpoints) - 1)

    def _edit_ep(self) -> None:
        i = self.eps.GetSelection()
        if i < 0:
            return
        with EndpointDialog(self, self.app, self.contact.endpoints[i]) as d:
            if d.ShowModal() == wx.ID_OK:
                self.contact.endpoints[i] = d.ep
                self._fill_eps(i)

    def _del_ep(self) -> None:
        i = self.eps.GetSelection()
        if i >= 0:
            del self.contact.endpoints[i]
            self._fill_eps(max(0, i - 1))

    def _primary(self) -> None:
        i = self.eps.GetSelection()
        if i > 0:
            self.contact.endpoints.insert(0, self.contact.endpoints.pop(i))
            self._fill_eps(0)

    def _ok(self) -> None:
        c = self.contact
        if c.endpoints and not c.primary.host and c.primary.protocol not in ("docker", "custom", "web"):
            if not c.provider:
                if c.id not in self.app.store.contacts:
                    c.primary.protocol = protocols.default_for_os(self.os.get())
                with EndpointDialog(self, self.app, c.primary) as d:
                    if d.ShowModal() != wx.ID_OK:
                        raise VmcError(_("An endpoint host is required."))
                    c.endpoints[0] = d.ep
                    self._fill_eps()
        meta = self.meta.value()
        c.name = self.name.GetValue().strip() or (c.primary.host if c.primary else "")
        if not c.name:
            raise VmcError(_("A name is required."))
        c.os = self.os.get()
        c.icon = self.icon.ref
        c.group = self.group.get()
        c.tags = self.tags.value()
        c.description = self.desc.GetValue().strip()
        ip = self.public_ip.GetValue().strip()
        if ip and not geoip.is_ip(ip):
            raise VmcError(_("Invalid IP address: {value}").format(value=ip))
        c.public_ip = ip
        if self.default_ip is not None:
            chosen = self.default_ip.get() or ""
            known = set(self._ips)
            if chosen:
                for e in c.endpoints:
                    if e.host in known:
                        e.host = chosen
                    fb = e.options.get("fallback")
                    if isinstance(fb, dict) and fb.get("host") in known:
                        fb["host"] = chosen
                if geoip.is_public(chosen):
                    c.public_ip = chosen
                elif not c.public_ip:
                    c.public_ip = geoip.public_ip(c)
        c.prefer_ip = self.prefer_ip.get()
        c.monitor = self.monitor.get()
        c.favorite = self.fav.GetValue()
        c.template = self.tmpl.GetValue()
        c.metadata = meta


def swatch(color: str) -> wx.Bitmap:
    bmp = wx.Bitmap(16, 16, 32)
    bmp.UseAlpha()
    dc = wx.MemoryDC(bmp)
    gc = wx.GraphicsContext.Create(dc)
    gc.SetPen(wx.TRANSPARENT_PEN)
    gc.SetBrush(wx.Brush(wx.Colour(color)))
    gc.DrawEllipse(1, 1, 14, 14)
    del gc
    dc.SelectObject(wx.NullBitmap)
    return bmp


class GroupDialog(wx.Dialog):
    def __init__(self, parent, app, group: Group):
        super().__init__(parent, title=_("Smart group") if group.query else _("Group"), size=(720, 540),
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.group = Group.from_dict(group.to_dict())
        g = self.group
        self.smart = bool(g.query)
        root = wx.BoxSizer(wx.VERTICAL)
        names = ("folder", "adjustments-horizontal") if self.smart else ("folder", "adjustments-horizontal", "table")
        nb = icons.notebook(self, names)

        page = wx.Panel(nb)
        form = Form(page)
        self.name = form.text(_("Name"), g.name)
        self.kind = form.row(_("Kind"), IconChoice(page, [(k, group_kind_label(k), icons.bitmap(icons.GROUP[k]))
                                                          for k in GROUP_KINDS], g.kind))
        self.parent_choice = form.row(_("Parent"), group_choice(
            page, app.store, group_items(app.store, g.id, _("(Top level)")), g.parent))
        colors = [("", _("Default"), icons.bitmap("circle-minus"))] + [(c, c, swatch(c)) for c in PALETTE]
        if g.color and g.color not in PALETTE:
            colors.append((g.color, g.color, swatch(g.color)))
        self.color = form.row(_("Color"), IconChoice(page, colors, g.color))
        self.tags = form.row(_("Tags"), TagInput(page, g.tags, known_tags(app.store)))
        self.desc = form.text(_("Description"), g.description, wx.TE_MULTILINE)
        form.AddGrowableRow(form.GetEffectiveRowsCount() - 1, 1)
        ps = wx.BoxSizer(wx.VERTICAL)
        ps.Add(form, 1, wx.EXPAND | wx.ALL, 10)
        page.SetSizer(ps)
        icons.page(nb, page, _("General"))

        page = wx.Panel(nb)
        form = Form(page)
        if self.smart:
            self.query = form.text(_("Query"), g.query.strip())
            self.query.SetHint("tag:prod state:down")
        else:
            d = g.defaults
            self.user = form.text(_("Default user"), d.get("user", ""))
            self.secret = form.row(_("Default password"), SecretField(page, app.vault, d.get("credential", "")))
            self.identity = form.text(_("Default identity file"), d.get("identity", ""))
            self.route = form.row(_("Default route"), Choice(page, route_items(app.store), d.get("route", "")))
            self.protocol = form.row(_("Default protocol"), proto_choice(
                page, [("", _("Inherit from group"))] + [(p.id, proto_label(p)) for p in protocols.REGISTRY.values()],
                d.get("protocol", "")))
            self.os = form.row(_("Default OS"), os_choice(
                page, [("", _("Inherit from group"))] + [(o, os_label(o)) for o in OS_TYPES], d.get("os", "")))
            self.monitor = form.row(_("Monitoring"), Choice(page, monitor_items(), d.get("monitor")))
        self.sort = form.row(_("Sort contacts by"), Choice(page, [(k, _(SORT_LABELS[k])) for k in GROUP_SORTS], g.sort))
        ps = wx.BoxSizer(wx.VERTICAL)
        ps.Add(form, 1, wx.EXPAND | wx.ALL, 10)
        page.SetSizer(ps)
        icons.page(nb, page, _("Query") if self.smart else _("Defaults"))

        self.meta = None
        if not self.smart:
            page = wx.Panel(nb)
            ps = wx.BoxSizer(wx.VERTICAL)
            self.meta = MetadataTable(page, g.metadata, app.store.inherited_metadata(g.parent))
            ps.Add(self.meta, 1, wx.EXPAND | wx.ALL, 10)
            page.SetSizer(ps)
            icons.page(nb, page, _("Metadata"))
        root.Add(nb, 1, wx.EXPAND | wx.ALL, 8)
        dialog_buttons(self, root)
        self.SetSizer(root)
        guarded(self, self._ok)
        self.name.SetFocus()

    def _ok(self) -> None:
        g = self.group
        g.name = self.name.GetValue().strip()
        if not g.name:
            raise VmcError(_("A name is required."))
        g.parent = self.parent_choice.get()
        g.kind = self.kind.get()
        g.color = self.color.get()
        g.tags = self.tags.value()
        g.description = self.desc.GetValue().strip()
        g.sort = self.sort.get()
        if self.smart:
            g.query = self.query.GetValue().strip()
            if not g.query:
                raise VmcError(_("A query is required."))
            return
        g.metadata = self.meta.value()
        d = {}
        u = V.user(self.user.GetValue())
        if u:
            d["user"] = u
        for key, val in (("identity", self.identity.GetValue().strip()), ("route", self.route.get()),
                         ("protocol", self.protocol.get()), ("os", self.os.get())):
            if val:
                d[key] = val
        if self.monitor.get() is not None:
            d["monitor"] = self.monitor.get()
        ref = self.secret.commit()
        if ref:
            d["credential"] = ref
        g.defaults = d


class TagsDialog(wx.Dialog):
    def __init__(self, parent, title: str, suggestions):
        super().__init__(parent, title=title, size=(480, 180), style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        root = wx.BoxSizer(wx.VERTICAL)
        self.input = TagInput(self, (), suggestions)
        root.Add(self.input, 0, wx.EXPAND | wx.ALL, 12)
        root.AddStretchSpacer()
        dialog_buttons(self, root)
        self.SetSizer(root)
        self.tags: list = []
        guarded(self, self._ok)
        self.input.entry.SetFocus()

    def _ok(self) -> None:
        self.tags = self.input.value()


class HopDialog(wx.Dialog):
    def __init__(self, parent, app, hop: Hop):
        super().__init__(parent, title=_("Route hop"))
        self.hop = copy.deepcopy(hop)
        root = wx.BoxSizer(wx.VERTICAL)
        form = Form(self)
        self.kind = form.row(_("Type"), IconChoice(self, [(h.id, hop_label(h), icons.bitmap(icons.HOP.get(h.id, "route"))) for h in routes.REGISTRY.values()], hop.kind))
        self.host = form.text(_("Host"), hop.host)
        self.port = form.text(_("Port"), hop.port or "")
        self.user = form.text(_("User"), hop.user)
        self.secret = form.row(_("Password"), SecretField(self, app.vault, hop.credential))
        root.Add(form, 0, wx.EXPAND | wx.ALL, 12)
        self.opts = OptionForm(self, app.store)
        root.Add(self.opts, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, 12)
        dialog_buttons(self, root)
        self.SetSizer(root)
        self.kind.Bind(wx.EVT_COMBOBOX, lambda e: self._kind({}))
        self._kind(hop.options)
        guarded(self, self._ok)

    def _kind(self, values) -> None:
        k = routes.get(self.kind.get())
        self.port.SetHint(str(k.default_port))
        self.opts.build(k.options, values)
        self.Fit()
        self.SetSize((max(460, self.GetSize().width), self.GetSize().height))

    def _ok(self) -> None:
        h = self.hop
        h.kind = self.kind.get()
        h.host = V.host(self.host.GetValue())
        h.port = parse_port(self.port.GetValue())
        h.user = self.user.GetValue().strip()
        if h.kind == "ssh":
            V.user(h.user)
        h.options = self.opts.values()
        h.credential = self.secret.commit()


class RouteDialog(wx.Dialog):
    def __init__(self, parent, app, route: Route):
        super().__init__(parent, title=_("Route"), size=(560, 380), style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.app = app
        self.route = Route.from_dict(route.to_dict())
        root = wx.BoxSizer(wx.VERTICAL)
        form = Form(self)
        self.name = form.text(_("Name"), route.name)
        root.Add(form, 0, wx.EXPAND | wx.ALL, 12)
        root.Add(wx.StaticText(self, label=_("Hops are traversed from top to bottom.")), 0, wx.LEFT, 12)
        self.list = IconList(self, self._edit)
        root.Add(self.list, 1, wx.EXPAND | wx.ALL, 12)
        row = wx.BoxSizer(wx.HORIZONTAL)
        for label, name, fn in ((_("Add"), "plus", self._add), (_("Edit"), "edit", self._edit),
                                (_("Remove"), "trash", self._del), (_("Up"), "arrow-up", lambda: self._move(-1)),
                                (_("Down"), "arrow-down", lambda: self._move(1))):
            row.Add(icons.button(self, label, name, fn), 0, wx.RIGHT, 6)
        root.Add(row, 0, wx.LEFT, 12)
        dialog_buttons(self, root)
        self.SetSizer(root)
        self._fill()
        guarded(self, self._ok)

    def _fill(self, sel=0) -> None:
        rows = [(icons.HOP.get(h.kind, "route"), routes.describe([h])) for h in self.route.hops]
        self.list.fill(rows, min(sel, len(rows) - 1))

    def _add(self) -> None:
        with HopDialog(self, self.app, Hop()) as d:
            if d.ShowModal() == wx.ID_OK:
                self.route.hops.append(d.hop)
                self._fill(len(self.route.hops) - 1)

    def _edit(self) -> None:
        i = self.list.GetSelection()
        if i >= 0:
            with HopDialog(self, self.app, self.route.hops[i]) as d:
                if d.ShowModal() == wx.ID_OK:
                    self.route.hops[i] = d.hop
                    self._fill(i)

    def _del(self) -> None:
        i = self.list.GetSelection()
        if i >= 0:
            del self.route.hops[i]
            self._fill(max(0, i - 1))

    def _move(self, step) -> None:
        i = self.list.GetSelection()
        j = i + step
        if i >= 0 and 0 <= j < len(self.route.hops):
            hs = self.route.hops
            hs[i], hs[j] = hs[j], hs[i]
            self._fill(j)

    def _ok(self) -> None:
        if not self.route.hops:
            raise VmcError(_("Add at least one hop."))
        self.route.name = self.name.GetValue().strip() or routes.describe(self.route.hops)


class ManagerDialog(wx.Dialog):
    """Generic list manager with add, edit and remove."""

    def __init__(self, parent, title, extra=()):
        super().__init__(parent, title=title, size=(620, 400), style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        root = wx.BoxSizer(wx.VERTICAL)
        self.list = IconList(self, self._edit)
        root.Add(self.list, 1, wx.EXPAND | wx.ALL, 10)
        row = wx.BoxSizer(wx.HORIZONTAL)
        for label, name, fn in ((_("Add"), "plus", self._add), (_("Edit"), "edit", self._edit),
                                (_("Remove"), "trash", self._del), *extra):
            row.Add(icons.button(self, label, name, fn), 0, wx.RIGHT, 6)
        row.AddStretchSpacer()
        row.Add(icons.decorate(wx.Button(self, wx.ID_CLOSE, _("Close")), "x"))
        root.Add(row, 0, wx.EXPAND | wx.ALL, 10)
        self.SetSizer(root)
        self.SetEscapeId(wx.ID_CLOSE)
        escape_closes(self)
        self.Bind(wx.EVT_BUTTON, lambda e: self.EndModal(wx.ID_CLOSE), id=wx.ID_CLOSE)
        self.items: list = []

    def fill(self) -> None:
        self.items = self.load()
        self.list.fill([(self.icon(i), self.label(i)) for i in self.items])

    def icon(self, item) -> str:
        return "route"

    def current(self):
        i = self.list.GetSelection()
        return self.items[i] if 0 <= i < len(self.items) else None

    def _add(self):
        self.edit(None)
        self.fill()

    def _edit(self):
        cur = self.current()
        if cur is not None:
            self.edit(cur)
            self.fill()

    def _del(self):
        cur = self.current()
        if cur is not None and confirm(self, _("Remove {name}?").format(name=self.label(cur))):
            self.remove(cur)
            self.fill()


class RoutesDialog(ManagerDialog):
    def __init__(self, parent, app):
        super().__init__(parent, _("Routes"))
        self.app = app
        self.fill()

    def load(self):
        return sorted(self.app.store.routes.values(), key=lambda r: r.name.lower())

    def label(self, r):
        return f"{r.name}  —  {routes.describe(r.hops)}"

    def edit(self, r):
        with RouteDialog(self, self.app, r or Route()) as d:
            if d.ShowModal() == wx.ID_OK:
                before = self.app.credential_refs()
                self.app.store.save("routes", d.route)
                self.app.gc_credentials(before)

    def remove(self, r):
        before = self.app.credential_refs()
        self.app.store.delete_route(r.id)
        self.app.gc_credentials(before)


class ForwardDialog(wx.Dialog):
    def __init__(self, parent, app, fwd: PortForward):
        super().__init__(parent, title=_("Port forward"))
        self.fwd = PortForward.from_dict(fwd.to_dict())
        root = wx.BoxSizer(wx.VERTICAL)
        form = Form(self)
        self.name = form.text(_("Name"), fwd.name)
        items = sorted(((c.id, c.name) for c in app.store.contacts.values()
                        if any(e.protocol == "ssh" for e in c.endpoints)), key=lambda x: x[1].lower())
        self.contact = form.row(_("Contact"), Choice(self, items, fwd.contact))
        self.kind = form.row(_("Type"), Choice(self, [("L", _("Local (-L)")), ("R", _("Remote (-R)")),
                                                      ("D", _("Dynamic (-D)"))], fwd.kind))
        self.spec = form.text(_("Specification"), fwd.spec)
        self.spec.SetHint("8080:localhost:80")
        root.Add(form, 1, wx.EXPAND | wx.ALL, 12)
        dialog_buttons(self, root)
        self.SetSizerAndFit(root)
        self.SetSize((460, self.GetSize().height))
        guarded(self, self._ok)

    def _ok(self):
        f = self.fwd
        f.contact = self.contact.get() or ""
        if not f.contact:
            raise VmcError(_("Choose a contact with an SSH endpoint."))
        f.kind = self.kind.get()
        f.spec = check_forward(self.spec.GetValue().strip())
        f.name = self.name.GetValue().strip() or f"-{f.kind} {f.spec}"


class ForwardsDialog(ManagerDialog):
    def __init__(self, parent, app, contact: str = ""):
        super().__init__(parent, _("Port forwards"), extra=((_("Start"), "player-play", self._start),))
        self.app = app
        self.contact = contact
        self.fill()

    def load(self):
        fs = self.app.store.forwards.values()
        return sorted((f for f in fs if not self.contact or f.contact == self.contact), key=lambda f: f.name.lower())

    def icon(self, f):
        return "arrows-left-right"

    def label(self, f):
        c = self.app.store.contacts.get(f.contact)
        return f"{f.name}  —  -{f.kind} {f.spec}  ({c.name if c else '?'})"

    def edit(self, f):
        with ForwardDialog(self, self.app, f or PortForward(contact=self.contact)) as d:
            if d.ShowModal() == wx.ID_OK:
                self.app.store.save("forwards", d.fwd)

    def remove(self, f):
        self.app.store.delete("forwards", f.id)

    def _start(self):
        f = self.current()
        if f is None:
            return
        try:
            self.app.sessions.open_forward(f)
        except VmcError as e:
            error(self, e)
