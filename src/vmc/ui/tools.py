# Copyright (C) 2026 Lenik <vmcontacts@bodz.net>
# SPDX-License-Identifier: AGPL-3.0-or-later

from __future__ import annotations

import time

import wx

from .. import validate as V
from ..i18n import _
from ..model import VmcError
from ..monitor import uptime
from ..search import search
from . import icons, theme
from .editor import IconList
from .common import STATE_COLORS, confirm, escape_closes, fmt_duration, fmt_time, later
from .views import endpoint_text


class QuickConnect(wx.Dialog):
    def __init__(self, parent, app):
        super().__init__(parent, title=_("Quick connect"), size=(560, 380))
        self.app = app
        self.choice = None
        self.matches: list = []
        root = wx.BoxSizer(wx.VERTICAL)
        self.text = wx.TextCtrl(self, style=wx.TE_PROCESS_ENTER)
        self.text.SetHint(_("Contact name or user@host:port"))
        root.Add(self.text, 0, wx.EXPAND | wx.ALL, 10)
        self.list = IconList(self, self._go)
        root.Add(self.list, 1, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        self.SetSizer(root)
        escape_closes(self)
        self.text.Bind(wx.EVT_TEXT, lambda e: self._update())
        self.text.Bind(wx.EVT_TEXT_ENTER, lambda e: self._go())
        self.text.Bind(wx.EVT_KEY_DOWN, self._key)
        self._update()
        self.text.SetFocus()

    def _update(self) -> None:
        q = self.text.GetValue().strip()
        pool = [c for c in self.app.store.contacts.values() if not c.template]
        hits = search(self.app.store, q, pool) if q else pool
        hits.sort(key=lambda c: (-c.last_used, c.name.lower()))
        self.matches = hits[:50]
        items = [(icons.PROTOCOL.get(c.primary.protocol if c.primary else "", "plug"),
                  f"{c.name}   {endpoint_text(self.app.store, c)}") for c in self.matches]
        self.raw = ""
        if q:
            try:
                V.parse_target(q)
                if not hits or any(ch in q for ch in ".@:"):
                    self.raw = q
                    items.append(("bolt", _("Connect to {target}").format(target=q)))
            except VmcError:
                pass
        self.list.fill(items, 0)

    def _key(self, e) -> None:
        k = e.GetKeyCode()
        n = self.list.GetItemCount()
        if k in (wx.WXK_DOWN, wx.WXK_UP) and n:
            i = max(0, min(n - 1, self.list.GetSelection() + (1 if k == wx.WXK_DOWN else -1)))
            self.list.Select(i)
            self.list.EnsureVisible(i)
            return
        e.Skip()

    def _go(self) -> None:
        i = self.list.GetSelection()
        if i < 0:
            return
        self.choice = self.matches[i] if i < len(self.matches) else self.raw
        self.EndModal(wx.ID_OK)


class LogDialog(wx.Dialog):
    def __init__(self, parent, app, contact: str = ""):
        super().__init__(parent, title=_("Connection log"), size=(900, 480),
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.app = app
        self.contact = contact
        root = wx.BoxSizer(wx.VERTICAL)
        self.list = wx.ListCtrl(self, style=wx.LC_REPORT)
        self.images = icons.ImageSet(16)
        self.list.AssignImageList(self.images.list, wx.IMAGE_LIST_SMALL)
        for i, (label, w) in enumerate(((_("Started"), 150), (_("Name"), 140), (_("Endpoint"), 220),
                                        (_("Route"), 180), (_("Duration"), 80), (_("Exit status"), 80))):
            self.list.InsertColumn(i, label, width=w)
        root.Add(self.list, 1, wx.EXPAND | wx.ALL, 10)
        row = wx.BoxSizer(wx.HORIZONTAL)
        clear = icons.decorate(wx.Button(self, label=_("Clear log")), "trash")
        clear.Bind(wx.EVT_BUTTON, self._clear)
        row.Add(clear)
        row.AddStretchSpacer()
        close = icons.decorate(wx.Button(self, wx.ID_CLOSE, _("Close")), "x")
        close.Bind(wx.EVT_BUTTON, lambda e: self.EndModal(wx.ID_CLOSE))
        row.Add(close)
        root.Add(row, 0, wx.EXPAND | wx.ALL, 10)
        self.SetEscapeId(wx.ID_CLOSE)
        self.SetSizer(root)
        escape_closes(self)
        self._fill()

    def _fill(self) -> None:
        self.list.DeleteAllItems()
        for i, l in enumerate(self.app.store.logs(self.contact)):
            scheme = l.endpoint.split("://")[0]
            self.list.InsertItem(i, fmt_time(l.started), self.images.get(icons.PROTOCOL.get(scheme, "plug")))
            vals = (l.name, l.endpoint, l.route or _("Direct"),
                    fmt_duration(l.ended - l.started) if l.ended else _("Active"),
                    "" if l.status is None else str(l.status))
            for col, v in enumerate(vals, start=1):
                self.list.SetItem(i, col, v)

    def _clear(self, _e) -> None:
        if confirm(self, _("Clear the whole connection log?")):
            self.app.store.clear_logs()
            self._fill()


class SessionsDialog(wx.Dialog):
    def __init__(self, parent, app):
        super().__init__(parent, title=_("Active sessions"), size=(560, 340),
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.app = app
        root = wx.BoxSizer(wx.VERTICAL)
        self.list = IconList(self, lambda: None)
        root.Add(self.list, 1, wx.EXPAND | wx.ALL, 10)
        row = wx.BoxSizer(wx.HORIZONTAL)
        stop = icons.decorate(wx.Button(self, label=_("Disconnect")), "plug-off")
        stop.Bind(wx.EVT_BUTTON, self._stop)
        row.Add(stop)
        row.AddStretchSpacer()
        close = icons.decorate(wx.Button(self, wx.ID_CLOSE, _("Close")), "x")
        close.Bind(wx.EVT_BUTTON, lambda e: self.EndModal(wx.ID_CLOSE))
        row.Add(close)
        root.Add(row, 0, wx.EXPAND | wx.ALL, 10)
        self.SetEscapeId(wx.ID_CLOSE)
        self.SetSizer(root)
        escape_closes(self)
        cb = lambda t, p: wx.CallAfter(self._fill)  # noqa: E731
        self.unsubs = [app.bus.subscribe("session.started", cb), app.bus.subscribe("session.ended", cb)]
        self.Bind(wx.EVT_WINDOW_DESTROY, self._destroyed)
        self._fill()

    def _destroyed(self, e) -> None:
        if e.GetEventObject() is self:
            for u in self.unsubs:
                u()
            self.unsubs = []
        e.Skip()

    def _fill(self) -> None:
        if not self:
            return
        i = self.list.GetSelection()
        self.items = self.app.sessions.sessions()
        now = time.time()
        self.list.fill([("arrows-left-right" if s.kind == "forward" else icons.PROTOCOL.get(s.protocol, "plug"),
                         f"{s.name}  [{s.protocol}{' ' + _('forward') if s.kind == 'forward' else ''}]  "
                         f"{fmt_duration(now - s.started)}") for s in self.items], i)

    def _stop(self, _e) -> None:
        i = self.list.GetSelection()
        if 0 <= i < len(self.items):
            self.items[i].stop()
            later(self, 300, self._fill)


class Timeline(wx.Panel):
    def __init__(self, parent, store):
        super().__init__(parent, size=(-1, 22))
        self.store = store
        self.samples: list = []
        self.span = 86400
        self.SetBackgroundStyle(wx.BG_STYLE_PAINT)
        self.Bind(wx.EVT_PAINT, self._paint)

    def show(self, cid: str) -> float:
        now = time.time()
        self.samples = self.store.samples(cid, now - self.span) if cid else []
        self.Refresh()
        return uptime(self.samples, now)

    def _paint(self, _e) -> None:
        dc = wx.AutoBufferedPaintDC(self)
        dc.SetBackground(wx.Brush(theme.manager.color("insensitive_bg_color", wx.SYS_COLOUR_BTNSHADOW)))
        dc.Clear()
        w, h = self.GetClientSize()
        now = time.time()
        start = now - self.span
        dc.SetPen(wx.TRANSPARENT_PEN)
        for i, s in enumerate(self.samples):
            end = self.samples[i + 1].time if i + 1 < len(self.samples) else now
            x0 = int((s.time - start) / self.span * w)
            x1 = max(x0 + 1, int((end - start) / self.span * w))
            dc.SetBrush(wx.Brush(wx.Colour(STATE_COLORS.get(s.state, "#999999"))))
            dc.DrawRectangle(x0, 0, x1 - x0, h)
