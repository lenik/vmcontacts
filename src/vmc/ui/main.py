# Copyright (C) 2026 Lenik <vmcontacts@bodz.net>
# SPDX-License-Identifier: AGPL-3.0-or-later

from __future__ import annotations

import os
import sys
import time

import wx
import wx.adv

from .. import backup, geoip, metadata, protocols, routes
from ..i18n import N_, _
from ..model import OFFLINE, ONLINE, Contact, Endpoint, Group, VmcError
from ..search import search
from . import icons, theme
from .common import (STATE_COLORS, Icons, as_icon, background, confirm, error, fmt_time, group_bitmap, group_items,
                     later, os_label, proto_label, state_label)
from .editor import ContactDialog, ForwardsDialog, GroupDialog, RoutesDialog, TagsDialog, group_kind_label
from .explorer import ExplorerFrame
from .settings import SettingsDialog
from .tools import LogDialog, QuickConnect, SessionsDialog, Timeline
from .views import IconView, ListView
from .widgets import PropertyView, TagList, known_tags

POWER_LABELS = {"start": N_("Start"), "stop": N_("Stop"), "reboot": N_("Reboot")}


class Tray(wx.adv.TaskBarIcon):
    def __init__(self, frame):
        if sys.platform == "darwin":
            super().__init__(wx.adv.TBI_CUSTOM_STATUSITEM)
        else:
            super().__init__()
        self.frame = frame
        self.SetIcon(as_icon(frame.icons.bitmap("builtin:server", "linux", 24)), "vmcontacts")
        self.Bind(wx.adv.EVT_TASKBAR_LEFT_DOWN, lambda e: frame.reveal())

    def CreatePopupMenu(self):
        m = wx.Menu()
        favs = sorted((c for c in self.frame.store.contacts.values() if c.favorite and not c.template),
                      key=lambda c: c.name.lower())
        for c in favs[:20]:
            st = self.frame.state_of(c)
            item = wx.MenuItem(m, wx.ID_ANY, f"{c.name} ({state_label(st)})")
            item.SetBitmap(icons.bitmap(icons.STATE.get(st, "help-circle"), 16, STATE_COLORS.get(st)))
            m.Append(item)
            self.Bind(wx.EVT_MENU, lambda e, c=c: self.frame.connect(c), item)
        if favs:
            m.AppendSeparator()
        icons.menu_item(self, m, _("Show vmcontacts"), self.frame.reveal, "app-window")
        icons.menu_item(self, m, _("Quit"), self.frame.Close, "logout")
        return m


class MainFrame(wx.Frame):
    def __init__(self, app, version: str):
        super().__init__(None, title="vmcontacts", size=(1280, 780))
        self.app = app
        self.store = app.store
        self.version = version
        self.icons = Icons(self.store)
        self.scope = ("all", "")
        self.tray = None
        self._refresh_pending = False
        self._geo_ready = False
        self._prefix = ""
        self._prefix_time = 0.0
        self._nodes: dict = {}
        self.SetIcon(as_icon(self.icons.bitmap("builtin:server", "linux", 48)))

        self._menu()
        self._toolbar()
        outer = wx.SplitterWindow(self, style=wx.SP_LIVE_UPDATE | wx.SP_3DSASH)
        self.tree = wx.TreeCtrl(outer, style=wx.TR_HIDE_ROOT | wx.TR_HAS_BUTTONS | wx.TR_SINGLE)
        self.tree.Bind(wx.EVT_TREE_SEL_CHANGED, self._tree_sel)
        self.tree.Bind(wx.EVT_TREE_ITEM_RIGHT_CLICK, self._tree_menu)
        self.tree.Bind(wx.EVT_TREE_ITEM_ACTIVATED, self._tree_activate)
        self.tree.Bind(wx.EVT_TREE_BEGIN_DRAG, self._drag_start)
        self.tree.Bind(wx.EVT_TREE_END_DRAG, self._drag_end)
        self._drag = ""
        inner = wx.SplitterWindow(outer, style=wx.SP_LIVE_UPDATE | wx.SP_3DSASH)
        self.center = wx.Panel(inner)
        cs = wx.BoxSizer(wx.VERTICAL)
        self.icon_view = IconView(self.center, self)
        self.list_view = ListView(self.center, self)
        cs.Add(self.icon_view, 1, wx.EXPAND)
        cs.Add(self.list_view, 1, wx.EXPAND)
        self.center.SetSizer(cs)
        self.detail = self._detail(inner)
        inner.SplitVertically(self.center, self.detail, -340)
        inner.SetSashGravity(1.0)
        inner.SetMinimumPaneSize(200)
        outer.SplitVertically(self.tree, inner, 240)
        outer.SetMinimumPaneSize(140)
        self.CreateStatusBar(3)
        self.SetStatusWidths([-1, 180, 140])
        self._syncing = False
        self.gauge = wx.Gauge(self.GetStatusBar(), range=100, style=wx.GA_HORIZONTAL | wx.GA_SMOOTH)
        self.gauge.Hide()
        self.GetStatusBar().Bind(wx.EVT_SIZE, self._place_gauge)

        self.set_view(self.store.settings().get("view", "icon"))
        self.fill_tree()
        self.refresh()
        self._tray()

        self.unsubs = [
            app.bus.subscribe("contacts.changed", lambda t, p: wx.CallAfter(self.schedule_refresh)),
            app.bus.subscribe("state.updated", lambda t, p: wx.CallAfter(self._states, p["ids"])),
            app.bus.subscribe("state.alert", lambda t, p: wx.CallAfter(self._alert, p["changes"])),
            app.bus.subscribe("session.started", lambda t, p: wx.CallAfter(self._states, [p["session"].contact])),
            app.bus.subscribe("session.ended", lambda t, p: wx.CallAfter(self._ended, p["session"])),
        ]
        self.Bind(wx.EVT_CLOSE, self._close)
        later(self, 300, self._late_start)

    # setup
    def _late_start(self) -> None:
        if not self:
            return
        self.app.worker.run(self.app.logger.prune)
        from .. import importer
        self.app.worker.run(importer.refresh_os, self.app)
        self.app.monitor.start()
        self.app.monitor.set_visible(c.id for c in self.view_contacts)
        self._geo_ready = True
        self.app.geo.run()

    def _item(self, menu, label, fn, accel="", icon=""):
        if sys.platform == "darwin":
            std = {"settings": wx.ID_PREFERENCES, "logout": wx.ID_EXIT, "info-circle": wx.ID_ABOUT}.get(icon)
            if std is not None:
                item = menu.Append(std, f"{label}\t{accel}" if accel else label)
                self.Bind(wx.EVT_MENU, lambda e: fn(), item)
                return item
        return icons.menu_item(self, menu, label, fn, icon, accel)

    def _menu(self) -> None:
        mb = wx.MenuBar()
        m = wx.Menu()
        self._item(m, _("New contact"), self.new_contact, "Ctrl+N", "plus")
        self._item(m, _("New contact from template..."), self.from_template, icon="template")
        self._item(m, _("New group"), self.new_group, "Ctrl+Shift+N", "folder-plus")
        self._item(m, _("New smart group"), self.new_smart, icon="folder-search")
        m.AppendSeparator()
        self._item(m, _("Import from provider..."), self.import_provider, "Ctrl+I", "cloud-download")
        self._item(m, _("Import SSH config..."), self.import_ssh, icon="terminal-2")
        self._item(m, _("Import Remmina profiles..."), self.import_remmina, icon="device-desktop")
        self._item(m, _("Import backup..."), self.import_backup, icon="file-import")
        self._item(m, _("Export backup..."), self.export_backup, icon="file-export")
        self._item(m, _("Sync with cloud"), self.sync_cloud, "Ctrl+S", "cloud")
        m.AppendSeparator()
        self._item(m, _("Settings..."), self.settings, "Ctrl+,", "settings")
        self._item(m, _("Quit"), self.Close, "Ctrl+Q", "logout")
        mb.Append(m, _("&File"))

        m = wx.Menu()
        self._item(m, _("Connect"), self.on_activate, icon="plug-connected")
        self._item(m, _("Quick connect..."), self.quick_connect, "Ctrl+K", "bolt")
        self._item(m, _("Browse files"), self.files_selected, "Ctrl+Shift+F", "folder-open")
        self._item(m, _("Edit"), self.edit_selected, "Ctrl+E", "edit")
        self._item(m, _("Clone"), self.clone_selected, "Ctrl+D", "copy")
        self._item(m, _("Save as template"), self.save_template, icon="template")
        self._item(m, _("Toggle favorite"), self.toggle_favorite, "Ctrl+B", "star")
        self._item(m, _("Move to group..."), self.move_selected, icon="folder-share")
        self._item(m, _("Add tags..."), self.tag_selected, icon="tag")
        self._item(m, _("Remove tags..."), lambda: self.tag_selected(True), icon="tag-off")
        self._item(m, _("Refresh state"), self.refresh_selected, "F5", "refresh")
        self._item(m, _("Delete"), self.delete_selected, icon="trash")
        mb.Append(m, _("&Contact"))

        m = wx.Menu()
        self._item(m, _("Icon view"), lambda: self.set_view("icon"), "Ctrl+1", "layout-grid")
        self._item(m, _("List view"), lambda: self.set_view("list"), "Ctrl+2", "list-details")
        self._item(m, _("Find"), lambda: self.search.SetFocus(), "Ctrl+F", "search")
        m.AppendSeparator()
        self._item(m, _("Theme..."), self.choose_theme, icon="palette")
        mb.Append(m, _("&View"))

        m = wx.Menu()
        self._item(m, _("Routes..."), lambda: self._modal(RoutesDialog(self, self.app)), icon="route")
        self._item(m, _("Provider accounts..."), self.accounts, icon="cloud")
        self._item(m, _("Port forwards..."), lambda: self._modal(ForwardsDialog(self, self.app)),
                   icon="arrows-left-right")
        self._item(m, _("Active sessions..."), lambda: self._modal(SessionsDialog(self, self.app)), icon="activity")
        self._item(m, _("Connection log..."), lambda: self._modal(LogDialog(self, self.app)), icon="history")
        mb.Append(m, _("&Tools"))

        m = wx.Menu()
        self._item(m, _("About"), self.about, icon="info-circle")
        mb.Append(m, _("&Help"))
        self.SetMenuBar(mb)

    def _toolbar(self) -> None:
        tb = self.CreateToolBar(wx.TB_HORIZONTAL | wx.TB_TEXT | wx.TB_HORZ_LAYOUT | wx.TB_FLAT)
        tb.SetToolBitmapSize((18, 18))
        self.tool_icons = []
        for name, label, fn in (("plus", _("New"), self.new_contact),
                                ("plug-connected", _("Connect"), self.on_activate),
                                ("folder-open", _("Files"), self.files_selected),
                                ("cloud-download", _("Import"), self.import_provider),
                                ("bolt", _("Quick connect"), self.quick_connect),
                                ("refresh", _("Refresh"), self.refresh_selected)):
            t = tb.AddTool(wx.ID_ANY, label, icons.bitmap(name, 18), shortHelp=label)
            self.tool_icons.append((t.GetId(), name))
            self.Bind(wx.EVT_TOOL, lambda e, fn=fn: fn(), t)
        tb.AddSeparator()
        self.view_tools = {}
        for mode, name, label in (("icon", "layout-grid", _("Icon view")), ("list", "list-details", _("List view"))):
            t = tb.AddTool(wx.ID_ANY, "", icons.bitmap(name, 18), shortHelp=label, kind=wx.ITEM_RADIO)
            self.tool_icons.append((t.GetId(), name))
            self.view_tools[mode] = t.GetId()
            self.Bind(wx.EVT_TOOL, lambda e, mode=mode: self.set_view(mode), t)
        tb.AddStretchableSpace()
        self.search = wx.SearchCtrl(tb, size=(300, -1), style=wx.TE_PROCESS_ENTER)
        self.search.ShowCancelButton(True)
        self.search.SetDescriptiveText(_("Search, e.g. tag:prod state:down"))
        self.search.Bind(wx.EVT_TEXT, lambda e: self.schedule_refresh())
        tb.AddControl(self.search)
        t = tb.AddTool(wx.ID_ANY, "", icons.bitmap("settings", 18), shortHelp=_("Settings"))
        self.tool_icons.append((t.GetId(), "settings"))
        self.Bind(wx.EVT_TOOL, lambda e: self.settings(), t)
        tb.Realize()

    def _detail(self, parent) -> wx.Panel:
        p = wx.Panel(parent)
        s = wx.BoxSizer(wx.VERTICAL)
        head = wx.BoxSizer(wx.HORIZONTAL)
        self.d_icon = wx.StaticBitmap(p, bitmap=self.icons.bitmap("", "other", 56))
        head.Add(self.d_icon, 0, wx.RIGHT, 10)
        col = wx.BoxSizer(wx.VERTICAL)
        self.d_name = wx.StaticText(p, style=wx.ST_ELLIPSIZE_END)
        self.d_name.SetFont(self.d_name.GetFont().Scaled(1.25).Bold())
        col.Add(self.d_name, 0, wx.EXPAND)
        st = wx.BoxSizer(wx.HORIZONTAL)
        self.d_state_icon = wx.StaticBitmap(p, bitmap=icons.bitmap("help-circle", 14))
        st.Add(self.d_state_icon, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 4)
        self.d_state = wx.StaticText(p, style=wx.ST_ELLIPSIZE_END)
        st.Add(self.d_state, 1, wx.ALIGN_CENTER_VERTICAL)
        col.Add(st, 0, wx.EXPAND | wx.TOP, 4)
        head.Add(col, 1, wx.ALIGN_CENTER_VERTICAL)
        s.Add(head, 0, wx.EXPAND | wx.ALL, 10)
        self.d_desc = wx.StaticText(p)
        s.Add(self.d_desc, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        self.d_tags = TagList(p)
        s.Add(self.d_tags, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 10)
        self.d_launch = wx.BoxSizer(wx.HORIZONTAL)
        s.Add(self.d_launch, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 8)
        self.d_buttons = wx.BoxSizer(wx.VERTICAL)
        s.Add(self.d_buttons, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 8)
        self.d_actions = wx.BoxSizer(wx.HORIZONTAL)
        s.Add(self.d_actions, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)
        self.d_info = PropertyView(p)
        s.Add(self.d_info, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)
        self.d_uptime = wx.StaticText(p)
        s.Add(self.d_uptime, 0, wx.LEFT | wx.TOP, 8)
        self.d_timeline = Timeline(p, self.store)
        s.Add(self.d_timeline, 0, wx.EXPAND | wx.ALL, 8)
        p.SetSizer(s)
        return p

    def _tray(self) -> None:
        want = self.store.settings().get("tray", True) and wx.adv.TaskBarIcon.IsAvailable()
        if want and self.tray is None:
            self.tray = Tray(self)
        elif not want and self.tray is not None:
            self.tray.RemoveIcon()
            self.tray.Destroy()
            self.tray = None

    def reveal(self) -> None:
        self.Iconize(False)
        self.Show()
        self.Raise()

    # data
    def state_of(self, c) -> str:
        return self.app.monitor.state_of(c)

    def empty_text(self) -> str:
        if self.search.GetValue():
            return _("No contacts match the search.")
        return _("No contacts here. Press Ctrl+N to add one or Ctrl+I to import.")

    def set_view(self, mode: str) -> None:
        old = getattr(self, "view", None)
        sel = old.selection() if old else []
        self.view = self.list_view if mode == "list" else self.icon_view
        self.list_view.Show(self.view is self.list_view)
        self.icon_view.Show(self.view is self.icon_view)
        self.GetToolBar().ToggleTool(self.view_tools["list" if mode == "list" else "icon"], True)
        self.center.Layout()
        if old is not None:
            self.store.set_settings({"view": mode})
            self.refresh()
            self.view.select(sel)
            self.on_select()

    def fill_tree(self) -> None:
        self.tree.Freeze()
        first = not self._nodes
        expanded = {k for k, n in self._nodes.items() if n.IsOk() and self.tree.IsExpanded(n)}
        self.tree.DeleteAllItems()
        self._nodes = {}
        im = icons.ImageSet(16)
        self.tree.AssignImageList(im.list)
        root = self.tree.AddRoot("")
        live = [c for c in self.store.contacts.values() if not c.template]
        counts: dict = {}
        for c in live:
            for g in self.store.ancestry(c.group):
                counts[g.id] = counts.get(g.id, 0) + 1

        def add(parent, label, key, image):
            n = self.tree.AppendItem(parent, label, image, data=key)
            self._nodes[key] = n
            return n

        lib = add(root, _("Library"), ("section", "lib"), im.get("apps"))
        self.tree.SetItemBold(lib)
        add(lib, _("All contacts"), ("all", ""), im.get("server"))
        add(lib, _("Favorites"), ("fav", ""), im.get("star-filled", "#f2b01e"))
        add(lib, _("Recent"), ("recent", ""), im.get("clock"))
        add(lib, _("Online"), ("state", ONLINE), im.get(icons.STATE[ONLINE], STATE_COLORS[ONLINE]))
        add(lib, _("Offline"), ("state", OFFLINE), im.get(icons.STATE[OFFLINE], STATE_COLORS[OFFLINE]))
        add(lib, _("Templates"), ("tmpl", ""), im.get("template"))

        groups = add(root, _("Groups"), ("section", "groups"), im.get("folders"))
        self.tree.SetItemBold(groups)

        def walk(parent, gid):
            for g in self.store.children(gid):
                n = counts.get(g.id, 0)
                label = f"{g.name}  ({n})" if n and not g.query else g.name
                node = add(parent, label, ("group", g.id), im.add(("g", g.id), group_bitmap(g)))
                if g.color:
                    self.tree.SetItemTextColour(node, wx.Colour(g.color))
                walk(node, g.id)

        walk(groups, "")
        tags = sorted({t for c in live for t in c.tags}, key=str.lower)
        if tags:
            from .widgets import tag_color

            tn = add(root, _("Tags"), ("section", "tags"), im.get("tags"))
            self.tree.SetItemBold(tn)
            for t in tags:
                add(tn, t, ("tag", t), im.get("tag", tag_color(t)))
        if first:
            self.tree.ExpandAll()
        for k in expanded:
            if k in self._nodes:
                self.tree.Expand(self._nodes[k])
        if self.scope not in self._nodes:
            self.scope = ("all", "")
        self.tree.SelectItem(self._nodes[self.scope])
        self.tree.Thaw()

    def _tree_sel(self, e) -> None:
        item = e.GetItem()
        if item.IsOk():
            key = self.tree.GetItemData(item)
            if key and key[0] != "section" and key != self.scope:
                self.scope = key
                self.refresh()

    def _tree_activate(self, e) -> None:
        key = self.tree.GetItemData(e.GetItem())
        if key and key[0] == "group" and key[1] in self.store.groups:
            self.edit_group(self.store.groups[key[1]])
        else:
            e.Skip()

    def _drag_start(self, e) -> None:
        key = self.tree.GetItemData(e.GetItem())
        if key and key[0] == "group":
            self._drag = key[1]
            e.Allow()

    def _drag_end(self, e) -> None:
        gid, self._drag = self._drag, ""
        item = e.GetItem()
        if not gid or gid not in self.store.groups or not item.IsOk():
            return
        key = self.tree.GetItemData(item)
        if key == ("section", "groups"):
            parent = ""
        elif key and key[0] == "group" and not self.store.groups[key[1]].query:
            parent = key[1]
        else:
            return
        g = Group.from_dict(self.store.groups[gid].to_dict())
        if g.parent == parent or gid == parent:
            return
        g.parent = parent
        try:
            self.store.save_group(g)
        except VmcError as err:
            error(self, err)
            return
        wx.CallAfter(self._regrouped)

    def _regrouped(self) -> None:
        if self:
            self.fill_tree()
            self.refresh()

    def _tree_menu(self, e) -> None:
        item = e.GetItem()
        key = self.tree.GetItemData(item)
        m = wx.Menu()
        if key and key[0] == "group":
            g = self.store.groups[key[1]]
            if not g.query:
                self._item(m, _("New contact"), lambda: self.new_contact(g.id), icon="plus")
                self._item(m, _("New subgroup"), lambda: self.edit_group(Group(parent=g.id)), icon="folder-plus")
                self._item(m, _("New smart group"), lambda: self.edit_group(
                    Group(parent=g.id, query=self.search.GetValue().strip() or " ")), icon="folder-search")
                m.AppendSeparator()
            self._item(m, _("Edit group"), lambda: self.edit_group(g), icon="edit")
            self._item(m, _("Move up"), lambda: self.move_group(g, -1), icon="arrow-up")
            self._item(m, _("Move down"), lambda: self.move_group(g, 1), icon="arrow-down")
            m.AppendSeparator()
            self._item(m, _("Delete group"), lambda: self.delete_group(g), icon="trash")
        else:
            self._item(m, _("New group"), lambda: self.edit_group(Group()), icon="folder-plus")
            self._item(m, _("New smart group"), self.new_smart, icon="folder-search")
        self.tree.PopupMenu(m)
        m.Destroy()

    def move_group(self, g, step: int) -> None:
        sibs = self.store.children(g.parent)
        i = [x.id for x in sibs].index(g.id)
        j = i + step
        if not 0 <= j < len(sibs):
            return
        sibs[i], sibs[j] = sibs[j], sibs[i]
        for n, x in enumerate(sibs):
            x.order = n
            self.store.save("groups", x)
        self.fill_tree()

    def scoped(self) -> list:
        kind, val = self.scope
        allc = list(self.store.contacts.values())
        if kind == "tmpl":
            return [c for c in allc if c.template]
        live = [c for c in allc if not c.template]
        if kind == "fav":
            return [c for c in live if c.favorite]
        if kind == "recent":
            return sorted((c for c in live if c.last_used), key=lambda c: -c.last_used)[:30]
        if kind == "state":
            return [c for c in live if self.state_of(c) == val]
        if kind == "tag":
            return [c for c in live if val in c.tags]
        if kind == "group" and val in self.store.groups:
            g = self.store.groups[val]
            if g.query:
                return search(self.store, g.query, live, self.state_of)
            ids = {val} | self.store.descendants(val)
            return [c for c in live if c.group in ids]
        return live

    def schedule_refresh(self) -> None:
        if not self._refresh_pending:
            self._refresh_pending = True
            later(self, 120, self.refresh)
        if self._geo_ready:
            self.app.geo.run()

    def refresh(self) -> None:
        if not self:
            return
        self._refresh_pending = False
        cs = self.scoped()
        q = self.search.GetValue().strip()
        if q:
            cs = search(self.store, q, cs, self.state_of)
        if self.scope[0] != "recent":
            g = self.store.groups.get(self.scope[1]) if self.scope[0] == "group" else None
            order = g.sort if g else ""
            if order == "state":
                cs.sort(key=lambda c: (self.state_of(c), c.name.lower()))
            elif order == "os":
                cs.sort(key=lambda c: (c.os, c.name.lower()))
            elif order == "last_used":
                cs.sort(key=lambda c: -c.last_used)
            elif order == "latency":
                cs.sort(key=lambda c: c.latency or float("inf"))
            elif order == "name":
                cs.sort(key=lambda c: c.name.lower())
            else:
                cs.sort(key=lambda c: (not c.favorite, c.name.lower()))
        self.view_contacts = cs
        self.view.set_contacts(cs)
        self.app.monitor.set_visible(c.id for c in cs)
        self._status()
        self.on_select()

    def _status(self) -> None:
        live = [c for c in self.store.contacts.values() if not c.template]
        on = sum(1 for c in live if c.state == ONLINE)
        off = sum(1 for c in live if c.state == OFFLINE)
        if not self._syncing:
            self.SetStatusText(_("{shown} shown, {total} total, {on} online, {off} offline").format(
                shown=len(self.view_contacts), total=len(live), on=on, off=off), 0)
        self.SetStatusText(_("{n} active sessions").format(n=len(self.app.sessions.sessions())), 1)

    def _states(self, ids) -> None:
        if not self:
            return
        if self.scope[0] == "state" or "state:" in self.search.GetValue():
            self.schedule_refresh()
            return
        self.view.refresh_ids(ids)
        self._status()
        sel = self.view.selection()
        if len(sel) == 1 and sel[0] in ids:
            self._detail_state(self.store.contacts.get(sel[0]))

    def _ended(self, s) -> None:
        if not self:
            return
        self._states([s.contact])
        if s.status not in (0, None, -15) and (s.kind == "forward" or (s.proc and s.status == 255)):
            self.SetStatusText(_("{name} exited with status {status}").format(name=s.name, status=s.status), 0)

    def _alert(self, changes) -> None:
        if not self:
            return
        lines = [f"{c.name}: {state_label(old)} → {state_label(c.state)}" for c, old in changes[:5]]
        if len(changes) > 5:
            lines.append(_("and {n} more").format(n=len(changes) - 5))
        n = wx.adv.NotificationMessage("vmcontacts", "\n".join(lines), self)
        n.Show(timeout=5)
        self._note = n

    def selected(self) -> list:
        return [self.store.contacts[i] for i in self.view.selection() if i in self.store.contacts]

    def _detail_state(self, c) -> None:
        if c is None:
            return
        st = self.state_of(c)
        text = state_label(st) + (f"  ·  {c.latency:.0f} ms" if c.latency else "")
        if c.stale:
            text += "  ·  " + _("Stale")
        self.d_state.SetLabel(text)
        self.d_state_icon.SetBitmap(icons.bitmap(icons.STATE.get(st, "help-circle"), 14, STATE_COLORS.get(st)))
        self.d_state_icon.Show()
        up = self.d_timeline.show(c.id)
        self.d_uptime.SetLabel(_("Uptime over 24 hours: {pct:.1f}%").format(pct=up * 100)
                               if self.d_timeline.samples else _("No history yet"))

    def _describe(self, text: str) -> None:
        self.d_desc.SetLabel(text.replace("&", "&&"))
        self.d_desc.Wrap(max(200, self.detail.GetClientSize().width - 20))
        self.d_desc.Show(bool(text))

    def on_select(self) -> None:
        sel = self.selected()
        self.d_launch.Clear(True)
        self.d_buttons.Clear(True)
        self.d_actions.Clear(True)
        if len(sel) != 1:
            self.d_icon.Hide()
            self.d_state_icon.Hide()
            self.d_name.SetLabel(_("{n} selected").format(n=len(sel)) if sel else "")
            self.d_state.SetLabel("")
            self._describe("")
            self.d_tags.set_tags([])
            self.d_info.set_rows([])
            self.d_info.Hide()
            self.d_uptime.SetLabel("")
            self.d_timeline.show("")
            self.d_timeline.Hide()
            if sel:
                for label, name, fn in ((_("Connect all"), "plug-connected", self.on_activate),
                                        (_("Move to group..."), "folder-share", self.move_selected),
                                        (_("Add tags..."), "tag", self.tag_selected),
                                        (_("Refresh state"), "refresh", self.refresh_selected)):
                    self._dbtn(label, fn, name)
            elif self.scope[0] == "group" and self.scope[1] in self.store.groups:
                self._group_detail(self.store.groups[self.scope[1]])
            self.detail.Layout()
            return
        c = sel[0]
        self.d_icon.SetBitmap(self.icons.contact(c, 56, self.state_of(c)))
        self.d_icon.Show()
        self.d_timeline.Show()
        self.d_info.Show()
        self.d_name.SetLabel(c.name.replace("&", "&&"))
        self._describe(c.description)
        self.d_tags.set_tags(c.tags, self.store.inherited_tags(c.group))
        if c.template:
            self._dbtn(_("Create from template"), lambda: self.use_template(c), "template")
        else:
            n = len(c.endpoints) + (1 if any(e.protocol == "ssh" for e in c.endpoints) else 0)
            room = max(200, self.detail.GetClientSize().width - 16)
            self._launch_size = max(28, min(52, room // max(1, n) - 6))
            for i, e in enumerate(c.endpoints):
                p = protocols.REGISTRY.get(e.protocol)
                label = e.label or (proto_label(p) if p else e.protocol)
                tip = _("Connect with {name}").format(name=label)
                menu = None
                if self._can_sudo(c, e):
                    menu = [(tip, lambda i=i: self.connect(c, i), self._ep_icon(e)),
                            (_("Connect with SSH as root (sudo)"), lambda i=i: self.connect(c, i, True),
                             "user-shield")]
                self._dlaunch(self._ep_icon(e), tip, lambda i=i: self.connect(c, i), menu)
            if any(e.protocol == "ssh" for e in c.endpoints):
                menu = None
                if self._can_root_files(c):
                    menu = [(_("Browse files"), lambda: self.files(c), "folder-open"),
                            (_("Browse files as root"), lambda: self.files(c, True), "folder-cog")]
                self._dlaunch("folder-open", _("Browse files"), lambda: self.files(c), menu)
        self._dact("edit", _("Edit"), lambda: self.edit(c))
        self._dact("star-filled" if c.favorite else "star", _("Toggle favorite"), self.toggle_favorite)
        self._dact("copy", _("Clone"), self.clone_selected)
        if self.app.has_password(c):
            self._dact("key", _("Copy password"), lambda: self.copy_password(c))
        for a in self.app.power_actions(c):
            self._dact(icons.POWER[a], _(POWER_LABELS[a]), lambda a=a: self.power(c, a))
        self._dact("history", _("Connection log..."), lambda: self._modal(LogDialog(self, self.app, c.id)))
        self._dact("trash", _("Delete"), self.delete_selected)

        rows = [(c.os if c.os else "device-desktop", _("OS"), os_label(c.os), c.os)]
        if c.group:
            rows.append(("folder", _("Group"), self.store.group_path(c.group), None))
        acc = self.store.accounts.get(c.provider)
        if acc:
            rows.append((icons.PROVIDER.get(acc.kind, "cloud"), _("Provider"), acc.name, c.external_id))
        ip = geoip.public_ip(c)
        ip_text = geoip.public_ip_text(c)
        if ip_text:
            rows.append(("world", _("Public IP"), ip_text, None))
        region = geoip.region_text(c)
        if region:
            rows.append(("map-pin", _("Region"), region, (c.geo or {}).get("code")))
        if ip or c.prefer_ip is not None:
            rows.append(("world-www", _("Prefer IP address"), _("On") if geoip.prefers_ip(c) else _("Off"), None))
        if c.last_used:
            rows.append(("clock", _("Last used"), fmt_time(c.last_used), None))
        for e in c.endpoints:
            r = self.store.resolve(c, e)
            p = protocols.REGISTRY.get(e.protocol)
            text = p.describe(r) if p else e.protocol
            rt = self.store.routes.get(r.route)
            if rt:
                text += "  " + _("via {route}").format(route=routes.describe(rt.hops))
            rows.append((self._ep_icon(e), e.label or (proto_label(p) if p else e.protocol), text, None))
        shown_ips = set(geoip.public_ips(c))
        for k, v in c.metadata.items():
            if k == "public_ip" and v == ip:
                continue
            if k == "public_ips" and set(geoip.split_ips(v)) <= shown_ips:
                continue
            rows.append((metadata.icon(k), metadata.label(k), metadata.decode(k, v), v))
        for k, v in self.store.inherited_metadata(c.group).items():
            if k not in c.metadata:
                rows.append((metadata.icon(k), metadata.label(k),
                             _("{value} (from group)").format(value=metadata.decode(k, v)), v))
        self.d_info.set_rows(rows)
        self._detail_state(c)
        self.detail.Layout()

    def _group_detail(self, g) -> None:
        self.d_icon.SetBitmap(group_bitmap(g, 56))
        self.d_icon.Show()
        self.d_name.SetLabel(g.name.replace("&", "&&"))
        self.d_state.SetLabel(_("Smart group") if g.query else group_kind_label(g.kind))
        self._describe(g.description)
        self.d_tags.set_tags(g.tags, self.store.inherited_tags(g.parent))
        if not g.query:
            self._dbtn(_("New contact"), lambda: self.new_contact(g.id), "plus")
            self._dbtn(_("New subgroup"), lambda: self.edit_group(Group(parent=g.id)), "folder-plus")
        self._dbtn(_("Edit group"), lambda: self.edit_group(g), "edit")
        cs = self.view_contacts
        on = sum(1 for c in cs if self.state_of(c) == ONLINE)
        rows = [("list-tree", _("Path"), self.store.group_path(g.id), None),
                ("server", _("Contacts"), str(len(cs)), None),
                ("circle-check", _("Online"), str(on), None),
                ("folders", _("Subgroups"), str(len(self.store.children(g.id))), None)]
        if g.query:
            rows.append(("search", _("Query"), g.query, None))
        d = g.defaults
        if d.get("user"):
            rows.append(("user", _("Default user"), d["user"], None))
        if d.get("identity"):
            rows.append(("key", _("Default identity file"), d["identity"], None))
        if d.get("route"):
            rt = self.store.routes.get(d["route"])
            rows.append(("route", _("Default route"), rt.name if rt else _("Direct connection"), None))
        if d.get("protocol") in protocols.REGISTRY:
            rows.append((icons.PROTOCOL.get(d["protocol"], "plug"), _("Default protocol"),
                         proto_label(protocols.REGISTRY[d["protocol"]]), None))
        if d.get("os"):
            rows.append((d["os"] or "device-desktop", _("Default OS"), os_label(d["os"]), None))
        for k, v in self.store.inherited_metadata(g.id).items():
            rows.append((metadata.icon(k), metadata.label(k), metadata.decode(k, v), v))
        self.d_info.set_rows(rows)
        self.d_info.Show()

    @staticmethod
    def _ep_icon(e) -> str:
        if e.options.get("provider_extra") == "console":
            return "terminal"
        return icons.PROTOCOL.get(e.protocol, "plug")

    @staticmethod
    def _can_sudo(c, e) -> bool:
        from ..distro import is_windows
        return e.protocol == "ssh" and not is_windows(c.os) and e.options.get("provider_extra") != "console"

    def _can_root_files(self, c) -> bool:
        from ..distro import is_windows
        return not is_windows(c.os) and any(self._can_sudo(c, e) for e in c.endpoints)

    def _dlaunch(self, icon, tip, fn, menu=None) -> None:
        size = getattr(self, "_launch_size", 52)
        px = max(16, size - 20)
        b = wx.BitmapButton(self.detail, bitmap=icons.bitmap(icon, px), size=(size, size))
        b._vmc_icon = (icon, None, px)
        b.SetToolTip(tip)
        b.SetName(tip)
        b.Bind(wx.EVT_BUTTON, lambda e: wx.CallAfter(fn))
        if menu:
            def popup(_e):
                m = wx.Menu()
                for label, cb, name in menu:
                    icons.menu_item(b, m, label, lambda cb=cb: wx.CallAfter(cb), name)
                b.PopupMenu(m)
                m.Destroy()

            b.Bind(wx.EVT_CONTEXT_MENU, popup)
        self.d_launch.Add(b, 0, wx.RIGHT, 6)

    def _dbtn(self, label, fn, icon="") -> None:
        b = wx.Button(self.detail, label=label, style=wx.BU_LEFT)
        if icon:
            icons.decorate(b, icon)
        b.Bind(wx.EVT_BUTTON, lambda e: wx.CallAfter(fn))
        self.d_buttons.Add(b, 0, wx.EXPAND | wx.BOTTOM, 4)

    def _dact(self, icon, tip, fn) -> None:
        b = icons.tool(self.detail, icon, tip, lambda: wx.CallAfter(fn))
        self.d_actions.Add(b, 0, wx.RIGHT, 2)

    # actions
    def _modal(self, dlg) -> int:
        try:
            return dlg.ShowModal()
        finally:
            dlg.Destroy()
            self.refresh()

    def _current_group(self) -> str:
        kind, val = self.scope
        g = self.store.groups.get(val) if kind == "group" else None
        return g.id if g and not g.query else ""

    def on_key(self, e) -> None:
        k = e.GetKeyCode()
        if k == wx.WXK_DELETE:
            self.delete_selected()
        elif k == wx.WXK_F2:
            self.edit_selected()
        else:
            e.Skip()

    def on_char(self, e) -> None:
        if not self._prefix_nav(e):
            e.Skip()

    def _prefix_nav(self, e) -> bool:
        if e.ControlDown() or e.AltDown() or e.MetaDown() or e.CmdDown():
            return False
        uni = e.GetUnicodeKey()
        if uni in (wx.WXK_NONE, 0):
            return False
        ch = chr(uni)
        if not ch.isprintable() or ch.isspace():
            return False
        now = time.monotonic()
        if now - self._prefix_time > 1.0:
            self._prefix = ""
        self._prefix_time = now
        rows = list(self.view_contacts)
        if not rows:
            return True
        letter = ch.lower()
        cycle = bool(self._prefix) and set(self._prefix) == {letter}
        self._prefix = letter if cycle else self._prefix + letter
        needle = self._prefix
        names = [(i, c) for i, c in enumerate(rows) if (c.name or "").lower().startswith(needle)]
        if not names and len(needle) > 1:
            needle = letter
            self._prefix = needle
            names = [(i, c) for i, c in enumerate(rows) if (c.name or "").lower().startswith(needle)]
        if not names:
            self.SetStatusText(_("No contact starts with {prefix}").format(prefix=self._prefix), 0)
            return True
        sel = self.view.selection()
        cur = next((i for i, c in enumerate(rows) if sel and c.id == sel[0]), -1)
        pick = names[0]
        if cycle or (len(needle) == 1 and cur >= 0 and rows[cur].name.lower().startswith(needle)):
            pick = next((item for item in names if item[0] > cur), names[0])
        elif cur >= 0 and rows[cur].name.lower().startswith(needle):
            pick = (cur, rows[cur])
        self.view.select([pick[1].id])
        self.on_select()
        self.SetStatusText(pick[1].name, 0)
        return True

    def on_activate(self) -> None:
        sel = self.selected()
        if len(sel) > 5 and not confirm(self, _("Open {n} connections?").format(n=len(sel))):
            return
        for c in sel:
            if c.template:
                self.use_template(c)
            else:
                self.connect(c)

    def connect(self, c, index: int = 0, sudo: bool = False) -> None:
        background(self.app, lambda: self.app.sessions.connect(c, index, sudo=sudo), None,
                   lambda exc: self and error(self, exc))

    def quick_connect(self) -> None:
        with QuickConnect(self, self.app) as d:
            if d.ShowModal() != wx.ID_OK or d.choice is None:
                return
            choice = d.choice
        if isinstance(choice, str):
            background(self.app, lambda: self.app.sessions.quick_connect(choice), None,
                       lambda exc: self and error(self, exc))
        else:
            self.connect(choice)

    def on_context(self, win) -> None:
        sel = self.selected()
        m = wx.Menu()
        add = lambda label, fn, icon, menu=m: self._item(menu, label, fn, icon=icon)  # noqa: E731
        if not sel:
            add(_("New contact"), self.new_contact, "plus")
        else:
            c = sel[0]
            if len(sel) == 1 and c.template:
                add(_("Create from template"), lambda: self.use_template(c), "template")
            elif len(sel) == 1:
                for i, e in enumerate(c.endpoints):
                    p = protocols.REGISTRY.get(e.protocol)
                    label = e.label or (proto_label(p) if p else e.protocol)
                    add(_("Connect with {name}").format(name=label), lambda i=i: self.connect(c, i), self._ep_icon(e))
                    if self._can_sudo(c, e):
                        add(_("Connect with SSH as root (sudo)"), lambda i=i: self.connect(c, i, True), "user-shield")
                if any(e.protocol == "ssh" for e in c.endpoints):
                    add(_("Browse files"), lambda: self.files(c), "folder-open")
                    if self._can_root_files(c):
                        add(_("Browse files as root"), lambda: self.files(c, True), "folder-cog")
                    add(_("Port forwards..."), lambda: self._modal(ForwardsDialog(self, self.app, c.id)),
                        "arrows-left-right")
                acts = self.app.power_actions(c)
                if acts:
                    pm = wx.Menu()
                    for a in acts:
                        add(_(POWER_LABELS[a]), lambda a=a: self.power(c, a), icons.POWER[a], pm)
                    icons.submenu(m, pm, _("Power"), "power")
            else:
                add(_("Connect all"), self.on_activate, "plug-connected")
            if len(sel) == 1 and self.app.has_password(c):
                add(_("Copy password"), lambda: self.copy_password(c), "key")
            m.AppendSeparator()
            if len(sel) == 1:
                add(_("Edit"), lambda: self.edit(c), "edit")
                add(_("Clone"), self.clone_selected, "copy")
                add(_("Save as template"), self.save_template, "template")
                add(_("Connection log..."), lambda: self._modal(LogDialog(self, self.app, c.id)), "history")
            add(_("Toggle favorite"), self.toggle_favorite, "star")
            add(_("Move to group..."), self.move_selected, "folder-share")
            add(_("Add tags..."), self.tag_selected, "tag")
            add(_("Remove tags..."), lambda: self.tag_selected(True), "tag-off")
            add(_("Refresh state"), self.refresh_selected, "refresh")
            m.AppendSeparator()
            add(_("Delete"), self.delete_selected, "trash")
        win.PopupMenu(m)
        m.Destroy()

    def copy_password(self, c) -> None:
        def done(secret):
            if not self:
                return
            if wx.TheClipboard.Open():
                wx.TheClipboard.SetData(wx.TextDataObject(secret))
                wx.TheClipboard.Close()
                self.SetStatusText(_("Password for {name} copied").format(name=c.name), 0)

        background(self.app, lambda: self.app.password(c), done, lambda exc: self and error(self, exc))

    def new_contact(self, group=None) -> None:
        gid = self._current_group() if group is None else group
        os_name = self.store.inherited(gid, "os") or "linux"
        proto = self.store.inherited(gid, "protocol") or protocols.default_for_os(os_name)
        self.edit(Contact(group=gid, os=os_name, endpoints=[Endpoint(protocol=proto)]))

    def edit(self, c) -> None:
        with ContactDialog(self, self.app, self.icons, c) as d:
            if d.ShowModal() == wx.ID_OK:
                self.app.save_contact(d.contact)
                self.app.monitor.refresh([d.contact.id])
                from .. import importer
                self.app.worker.run(importer.refresh_os, self.app, [d.contact.id], True)
                self.fill_tree()
                self.refresh()
                self.view.select([d.contact.id])
                self.on_select()

    def edit_selected(self) -> None:
        sel = self.selected()
        if sel:
            self.edit(sel[0])

    def clone_selected(self) -> None:
        sel = self.selected()
        if sel:
            self.edit(sel[0].clone(_("{name} copy").format(name=sel[0].name)))

    def save_template(self) -> None:
        sel = self.selected()
        if sel:
            t = sel[0].clone(sel[0].name)
            t.template = True
            t.favorite = False
            self.app.save_contact(t)

    def from_template(self) -> None:
        ts = sorted((c for c in self.store.contacts.values() if c.template), key=lambda c: c.name.lower())
        if not ts:
            error(self, _("There are no templates yet."))
            return
        with wx.SingleChoiceDialog(self, _("Choose a template"), _("New contact from template..."),
                                   [t.name for t in ts]) as d:
            if d.ShowModal() == wx.ID_OK:
                self.use_template(ts[d.GetSelection()])

    def use_template(self, t) -> None:
        e = t.primary
        if e and e.protocol == "docker" and e.options.get("image"):
            self._start_image(t)
            return
        c = t.clone(t.name)
        if self._current_group():
            c.group = self._current_group()
        self.edit(c)

    def _start_image(self, t) -> None:
        from .. import providers

        e = t.primary
        acc = self.store.accounts.get(e.options.get("account") or t.provider)
        if acc is None:
            error(self, _("The provider account for this image no longer exists."))
            return
        name = wx.GetTextFromUser(_("Container name"), _("Start container"), parent=self).strip()
        if not name:
            return
        prov = providers.create(acc, self.app)

        def work():
            from .. import importer

            prov.start_image(e.options["image"], name)
            machines = prov.discover()
            importer.apply(self.app, acc, machines, {f"container:{name}"})
            return self.store.find_external(acc.id, f"container:{name}")

        background(self.app, work, lambda c: c and self.connect(c), lambda exc: self and error(self, exc))

    def toggle_favorite(self) -> None:
        sel = self.selected()
        if sel:
            val = not all(c.favorite for c in sel)
            for c in sel:
                c.favorite = val
            self.store.save_contacts(sel)
            self.refresh()

    def move_selected(self) -> None:
        sel = self.selected()
        if not sel:
            return
        items = group_items(self.store)
        with wx.SingleChoiceDialog(self, _("Move to"), _("Move to group..."), [l for _i, l in items]) as d:
            if d.ShowModal() == wx.ID_OK:
                self.app.move([c.id for c in sel], items[d.GetSelection()][0])
                self.fill_tree()

    def tag_selected(self, remove: bool = False) -> None:
        sel = self.selected()
        if not sel:
            return
        pool = sorted({t for c in sel for t in c.tags}, key=str.lower) if remove else known_tags(self.store)
        with TagsDialog(self, _("Remove tags...") if remove else _("Add tags..."), pool) as d:
            if d.ShowModal() == wx.ID_OK and d.tags:
                self.app.tag([c.id for c in sel], d.tags, remove)
                self.fill_tree()

    def refresh_selected(self) -> None:
        from .. import importer

        if self._syncing:
            return
        sel = self.selected()
        ids = [c.id for c in sel] if sel else None
        self._syncing = True
        self._sync_progress(0, _("Refreshing…"))

        def work():
            def progress(pct, msg):
                wx.CallAfter(self._sync_progress, pct, msg)

            return importer.refresh_state(self.app, ids, progress)

        def done(result):
            self._syncing = False
            if not self:
                return
            n = result.get("contacts", 0)
            err = result.get("errors") or []
            msg = _("Refreshed {n} contacts.").format(n=n)
            if err:
                msg += " " + err[0]
            self._sync_progress(100, msg)
            later(self, 800, self._sync_idle)
            self.fill_tree()
            self.refresh()

        def fail(exc):
            self._syncing = False
            if self:
                self.gauge.Hide()
                self._status()
                error(self, exc)

        background(self.app, work, done, fail)

    def delete_selected(self) -> None:
        sel = self.selected()
        if sel and confirm(self, _("Delete {n} contacts?").format(n=len(sel))):
            self.app.delete_contacts([c.id for c in sel])
            self.fill_tree()
            self.refresh()

    def power(self, c, action) -> None:
        if not confirm(self, _("{action} {name}?").format(action=_(POWER_LABELS[action]), name=c.name)):
            return
        background(self.app, lambda: self.app.power(c, action),
                   lambda r: self and self.SetStatusText(_("{action} requested for {name}").format(
                       action=_(POWER_LABELS[action]), name=c.name), 0),
                   lambda exc: self and error(self, exc))

    def files(self, c, root: bool = False) -> None:
        f = ExplorerFrame(self, self.app, c, root)
        if theme.manager.current:
            theme.manager.restyle(f)
        f.Show()

    def files_selected(self) -> None:
        for c in self.selected():
            if not c.template and any(e.protocol == "ssh" for e in c.endpoints):
                self.files(c)
                return

    def new_group(self) -> None:
        self.edit_group(Group(parent=self._current_group()))

    def new_smart(self) -> None:
        self.edit_group(Group(query=self.search.GetValue().strip() or " "))

    def edit_group(self, g) -> None:
        with GroupDialog(self, self.app, g) as d:
            if d.ShowModal() == wx.ID_OK:
                before = self.app.credential_refs()
                try:
                    self.store.save_group(d.group)
                except VmcError as e:
                    error(self, e)
                    return
                self.app.gc_credentials(before)
                self.fill_tree()
                self.refresh()

    def delete_group(self, g) -> None:
        if confirm(self, _("Delete group {name}? Its contacts move to the parent group.").format(name=g.name)):
            before = self.app.credential_refs()
            self.store.delete_group(g.id)
            self.app.gc_credentials(before)
            self.fill_tree()
            self.refresh()

    def import_provider(self) -> None:
        from .wizard import new_import

        new_import(self, self.app)
        self.app.geo.run()
        self.fill_tree()
        self.refresh()

    def accounts(self) -> None:
        from .wizard import AccountsDialog

        self._modal(AccountsDialog(self, self.app))

    def _imported(self, fn, path) -> None:
        try:
            n = fn(path)
        except (VmcError, OSError) as e:
            error(self, e)
            return
        self.fill_tree()
        self.refresh()
        wx.MessageBox(_("Imported {n} contacts.").format(n=n), "vmcontacts", wx.OK | wx.ICON_INFORMATION, self)

    def import_ssh(self) -> None:
        with wx.FileDialog(self, _("Import SSH config..."), defaultDir=os.path.expanduser("~/.ssh"),
                           defaultFile="config", style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST | wx.FD_SHOW_HIDDEN) as d:
            if d.ShowModal() == wx.ID_OK:
                self._imported(lambda p: backup.import_ssh_config(self.store, p, self._current_group()), d.GetPath())

    def import_remmina(self) -> None:
        with wx.DirDialog(self, _("Import Remmina profiles..."),
                          defaultPath=os.path.expanduser("~/.local/share/remmina")) as d:
            if d.ShowModal() == wx.ID_OK:
                self._imported(lambda p: backup.import_remmina(self.store, p), d.GetPath())

    def import_backup(self) -> None:
        with wx.FileDialog(self, _("Import backup..."), wildcard="JSON|*.json",
                           style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST) as d:
            if d.ShowModal() == wx.ID_OK:
                self._imported(lambda p: backup.import_file(self.store, p), d.GetPath())
                self.app.monitor.reload()

    def _place_gauge(self, e=None) -> None:
        if e:
            e.Skip()
        bar = self.GetStatusBar()
        if not bar or not getattr(self, "gauge", None):
            return
        rect = bar.GetFieldRect(2)
        if rect.width < 8 or rect.height < 8:
            return
        self.gauge.SetSize(max(24, rect.width - 8), max(10, rect.height - 6))
        self.gauge.SetPosition((rect.x + 4, rect.y + 3))

    def _sync_progress(self, pct: int, msg: str) -> None:
        if not self:
            return
        self.gauge.Show()
        self.gauge.SetValue(max(0, min(100, int(pct))))
        self.SetStatusText(msg, 0)
        self._place_gauge()

    def _sync_done(self, r) -> None:
        self._syncing = False
        if not self:
            return
        self.app.monitor.reload()
        self._sync_progress(100, _("Synced {n} contacts (rev {rev}).").format(n=r["contacts"], rev=r["rev"]))
        later(self, 800, self._sync_idle)

    def _sync_failed(self, exc) -> None:
        self._syncing = False
        if not self:
            return
        self.gauge.Hide()
        self._status()
        error(self, exc)

    def _sync_idle(self) -> None:
        if not self or self._syncing:
            return
        self.gauge.Hide()
        self._status()

    def sync_cloud(self) -> None:
        from .. import cloud

        if self._syncing:
            return
        self._syncing = True
        self._sync_progress(0, _("Syncing with cloud…"))

        def work():
            def progress(pct, msg):
                wx.CallAfter(self._sync_progress, pct, msg)

            return cloud.sync(self.app, progress)

        background(self.app, work, self._sync_done, self._sync_failed)

    def export_backup(self) -> None:
        with wx.FileDialog(self, _("Export backup..."), defaultFile="vmcontacts.json", wildcard="JSON|*.json",
                           style=wx.FD_SAVE | wx.FD_OVERWRITE_PROMPT) as d:
            if d.ShowModal() == wx.ID_OK:
                try:
                    n = backup.export_file(self.store, d.GetPath())
                except OSError as e:
                    error(self, e)
                    return
                self.SetStatusText(_("Exported {n} contacts.").format(n=n), 0)

    def settings(self) -> None:
        with SettingsDialog(self, self.app) as d:
            if d.ShowModal() == wx.ID_OK:
                self.app.monitor.reload()
                self._tray()

    def apply_theme(self, tid: str) -> None:
        theme.manager.apply(tid)
        theme.manager.restyle(self)
        tb = self.GetToolBar()
        for tid_, name in self.tool_icons:
            tb.SetToolNormalBitmap(tid_, icons.bitmap(name, 18))
        tb.Realize()
        self._menu()
        self.fill_tree()
        self.on_select()

    def choose_theme(self) -> None:
        from .. import themes

        if not themes.discover():
            error(self, _("No vibe-themes found. Install the vibe-themes-gtk package."))
            return
        current = self.store.settings().get("theme", "")
        with theme.ThemeDialog(self, current, self.apply_theme) as d:
            theme.manager.restyle(d)
            if d.ShowModal() == wx.ID_OK:
                self.store.set_settings({"theme": d.chosen})
                self.apply_theme(d.chosen)
            else:
                self.apply_theme(current)

    def about(self) -> None:
        info = wx.adv.AboutDialogInfo()
        info.SetName("vmcontacts")
        info.SetVersion(self.version)
        info.SetDescription(_("Manage and connect to remote machines like contacts."))
        info.SetCopyright("Copyright (C) 2026 Lenik")
        info.SetLicence("AGPL-3.0-or-later")
        wx.adv.AboutBox(info, self)

    def _close(self, e) -> None:
        if getattr(self, "_closing", False):
            return
        self._closing = True
        self.Hide()
        for u in self.unsubs:
            u()
        self.unsubs = []
        if self.tray is not None:
            self.tray.RemoveIcon()
            self.tray.Destroy()
            self.tray = None
        for win in list(wx.GetTopLevelWindows()):
            if win is not self:
                win.Destroy()
        self.app.close()
        wx.CallAfter(self.Destroy)
        wx.CallAfter(wx.GetApp().ExitMainLoop)


def run_gui(app, version: str) -> int:
    if sys.platform.startswith("linux") and not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        print(_("vmcontacts: no display available. Use --help for command-line usage."), file=sys.stderr)
        app.close()
        return 1
    os.environ.setdefault("NO_AT_BRIDGE", "1")
    wxapp = wx.App(False)
    wxapp.SetAppName("vmcontacts")
    theme.manager.apply(app.store.settings().get("theme", ""))
    frame = MainFrame(app, version)
    frame.Show()
    try:
        wxapp.MainLoop()
    finally:
        app.close()
    return 0
