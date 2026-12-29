# Copyright (C) 2026 Lenik <vmcontacts@bodz.net>
# SPDX-License-Identifier: AGPL-3.0-or-later

from __future__ import annotations

import wx
import wx.dataview as dv

from .. import geoip, protocols
from ..i18n import N_, _
from ..model import OFFLINE, STOPPED
from . import icons, theme
from .common import STATE_COLORS, as_icon, fmt_time, group_bitmap, os_label, state_label
from .widgets import tag_color


def endpoint_text(store, c) -> str:
    e = c.primary
    if e is None:
        return ""
    p = protocols.REGISTRY.get(e.protocol)
    if p is None:
        return e.protocol
    text = p.describe(store.resolve(c, e))
    return text + (f"  +{len(c.endpoints) - 1}" if len(c.endpoints) > 1 else "")


COLUMNS = (
    ("name", N_("Name"), 170),
    ("state", N_("State"), 100),
    ("endpoint", N_("Endpoint"), 220),
    ("public_ip", N_("Public IP"), 135),
    ("region", N_("Region"), 150),
    ("os", N_("OS"), 90),
    ("group", N_("Group"), 140),
    ("tags", N_("Tags"), 140),
    ("latency", N_("Latency"), 80),
    ("last_used", N_("Last used"), 150),
)


ICON_COLUMNS = ("name", "state", "endpoint", "public_ip", "region", "os", "group", "tags")


class ContactModel(dv.DataViewIndexListModel):
    def __init__(self, owner):
        super().__init__(0)
        self.owner = owner
        self.rows: list = []

    def set_rows(self, rows: list) -> None:
        self.rows = rows
        self.Reset(len(rows))

    def GetColumnCount(self):
        return len(COLUMNS)

    def GetColumnType(self, col):
        return "wxDataViewIconText" if COLUMNS[col][0] in ICON_COLUMNS else "string"

    def GetValueByRow(self, row, col):
        if row >= len(self.rows):
            return dv.DataViewIconText() if COLUMNS[col][0] in ICON_COLUMNS else ""
        c = self.rows[row]
        o = self.owner
        key = COLUMNS[col][0]
        if key == "name":
            icon = wx.Icon()
            icon.CopyFromBitmap(o.icons.contact(c, 20, o.state_of(c)))
            label = ("★ " if c.favorite else "") + c.name
            return dv.DataViewIconText(label, icon)
        if key == "state":
            st = o.state_of(c)
            return dv.DataViewIconText(state_label(st), icons.icon(icons.STATE.get(st, "help-circle"), 16,
                                                                   STATE_COLORS.get(st)))
        if key == "endpoint":
            e = c.primary
            return dv.DataViewIconText(endpoint_text(o.store, c), as_icon(icons.endpoint(e)) if e else wx.NullIcon)
        if key == "public_ip":
            ip = geoip.public_ip_text(c)
            return dv.DataViewIconText(ip, icons.icon("world") if ip else wx.NullIcon)
        if key == "region":
            g = c.geo or {}
            text = ", ".join(dict.fromkeys(v for v in (g.get("country"), g.get("city") or g.get("region")) if v))
            return dv.DataViewIconText(text, icons.icon("map-pin") if text else wx.NullIcon)
        if key == "os":
            return dv.DataViewIconText(os_label(c.os), as_icon(icons.os_bitmap(c.os)))
        if key == "group":
            g = o.store.groups.get(c.group)
            return dv.DataViewIconText(o.store.group_path(c.group), as_icon(group_bitmap(g)) if g else wx.NullIcon)
        if key == "tags":
            ic = icons.icon("tag", 16, tag_color(c.tags[0])) if c.tags else wx.NullIcon
            return dv.DataViewIconText(", ".join(c.tags), ic)
        if key == "latency":
            return f"{c.latency:.0f} ms" if c.latency else ""
        if key == "last_used":
            return fmt_time(c.last_used)
        return ""

    def SetValueByRow(self, value, row, col):
        return False

    def GetAttrByRow(self, row, col, attr):
        if row >= len(self.rows):
            return False
        c = self.rows[row]
        st = self.owner.state_of(c)
        if c.stale or st == STOPPED:
            attr.SetColour(wx.Colour("#999999"))
            return True
        if st == OFFLINE:
            attr.SetColour(wx.Colour("#b0b0b0"))
            return True
        if COLUMNS[col][0] == "state":
            attr.SetColour(wx.Colour(STATE_COLORS.get(self.owner.state_of(c), "#999999")))
            return True
        return False


class ListView(dv.DataViewCtrl):
    def __init__(self, parent, owner):
        super().__init__(parent, style=dv.DV_MULTIPLE | dv.DV_ROW_LINES)
        self.owner = owner
        self.model = ContactModel(owner)
        self.AssociateModel(self.model)
        self.sort_key = "name"
        self.sort_desc = False
        for i, (key, label, width) in enumerate(COLUMNS):
            if key in ICON_COLUMNS:
                self.AppendIconTextColumn(_(label), i, width=width)
            else:
                self.AppendTextColumn(_(label), i, width=width)
        self.Bind(dv.EVT_DATAVIEW_ITEM_ACTIVATED, lambda e: owner.on_activate())
        self.Bind(dv.EVT_DATAVIEW_SELECTION_CHANGED, lambda e: owner.on_select())
        self.Bind(dv.EVT_DATAVIEW_ITEM_CONTEXT_MENU, lambda e: owner.on_context(self))
        self.Bind(dv.EVT_DATAVIEW_COLUMN_HEADER_CLICK, self._sort)
        self.Bind(wx.EVT_KEY_DOWN, owner.on_key)
        self.GetMainWindow().Bind(wx.EVT_KEY_DOWN, owner.on_key)
        self.Bind(wx.EVT_CHAR, owner.on_char)
        self.GetMainWindow().Bind(wx.EVT_CHAR, owner.on_char)

    def _sort(self, e) -> None:
        col = e.GetDataViewColumn()
        if col is None:
            return
        key = COLUMNS[col.GetModelColumn()][0]
        self.sort_desc = not self.sort_desc if key == self.sort_key else False
        self.sort_key = key
        self.set_contacts(list(self.model.rows))

    def _key(self, c):
        k = self.sort_key
        if k == "state":
            return self.owner.state_of(c)
        if k == "endpoint":
            return endpoint_text(self.owner.store, c).lower()
        if k == "public_ip":
            ip = geoip.public_ip(c)
            return tuple(int(x) if x.isdigit() else 0 for x in ip.split(".")) if ip else ()
        if k == "region":
            return geoip.region_text(c).lower()
        if k == "group":
            return self.owner.store.group_path(c.group).lower()
        if k == "tags":
            return ",".join(c.tags).lower()
        v = getattr(c, k)
        return v.lower() if isinstance(v, str) else v

    def set_contacts(self, contacts: list) -> None:
        sel = set(self.selection())
        rows = sorted(contacts, key=self._key, reverse=self.sort_desc)
        self.model.set_rows(rows)
        self.select(sel)

    def select(self, ids) -> None:
        self.UnselectAll()
        for i, c in enumerate(self.model.rows):
            if c.id in ids:
                self.Select(self.model.GetItem(i))

    def selection(self) -> list:
        out = []
        for item in self.GetSelections():
            r = self.model.GetRow(item)
            if r < len(self.model.rows):
                out.append(self.model.rows[r].id)
        return out

    def refresh_ids(self, ids) -> None:
        ids = set(ids)
        for i, c in enumerate(self.model.rows):
            if c.id in ids:
                self.model.RowChanged(i)


class IconView(wx.ScrolledWindow):
    """Draws only the visible tiles of a contact grid."""

    W, H, ICON = 128, 118, 56

    def __init__(self, parent, owner):
        super().__init__(parent, style=wx.VSCROLL | wx.WANTS_CHARS)
        self.owner = owner
        self.rows: list = []
        self.sel: set = set()
        self.anchor = -1
        self.SetBackgroundStyle(wx.BG_STYLE_PAINT)
        self.SetScrollRate(0, 20)
        self.Bind(wx.EVT_PAINT, self._paint)
        self.Bind(wx.EVT_SIZE, self._size)
        self.Bind(wx.EVT_LEFT_DOWN, self._click)
        self.Bind(wx.EVT_LEFT_DCLICK, self._dclick)
        self.Bind(wx.EVT_RIGHT_DOWN, self._right)
        self.Bind(wx.EVT_KEY_DOWN, self._key)
        self.Bind(wx.EVT_CHAR, self.owner.on_char)

    def cols(self) -> int:
        return max(1, (self.GetClientSize().width - 8) // self.W)

    def _layout(self) -> None:
        n = (len(self.rows) + self.cols() - 1) // self.cols()
        self.SetVirtualSize((self.GetClientSize().width, n * self.H + 8))

    def _size(self, e) -> None:
        self._layout()
        self.Refresh()
        e.Skip()

    def set_contacts(self, contacts: list) -> None:
        self.rows = list(contacts)
        ids = {c.id for c in self.rows}
        self.sel &= ids
        self._layout()
        self.Refresh()

    def select(self, ids) -> None:
        self.sel = set(ids)
        for i, c in enumerate(self.rows):
            if c.id in self.sel:
                top = (i // self.cols()) * self.H
                _x, vy = self.GetViewStart()
                vh = self.GetClientSize().height
                if top < vy * 20 or top + self.H > vy * 20 + vh:
                    self.Scroll(0, max(0, (top - vh // 2) // 20))
                break
        self.Refresh()

    def selection(self) -> list:
        return [c.id for c in self.rows if c.id in self.sel]

    def refresh_ids(self, ids) -> None:
        self.Refresh()

    def _hit(self, pos) -> int:
        x, y = self.CalcUnscrolledPosition(pos)
        col, row = (x - 4) // self.W, (y - 4) // self.H
        if x < 4 or y < 4 or col >= self.cols():
            return -1
        i = row * self.cols() + col
        return i if 0 <= i < len(self.rows) else -1

    def _click(self, e) -> None:
        self.SetFocus()
        i = self._hit(e.GetPosition())
        if i < 0:
            self.sel.clear()
        else:
            cid = self.rows[i].id
            if e.ControlDown():
                self.sel ^= {cid}
                self.anchor = i
            elif e.ShiftDown() and 0 <= self.anchor < len(self.rows):
                a, b = sorted((self.anchor, i))
                self.sel = {c.id for c in self.rows[a : b + 1]}
            else:
                self.sel = {cid}
                self.anchor = i
        self.Refresh()
        self.owner.on_select()

    def _dclick(self, e) -> None:
        if self._hit(e.GetPosition()) >= 0:
            self.owner.on_activate()

    def _right(self, e) -> None:
        i = self._hit(e.GetPosition())
        if i >= 0 and self.rows[i].id not in self.sel:
            self.sel = {self.rows[i].id}
            self.anchor = i
            self.Refresh()
            self.owner.on_select()
        self.owner.on_context(self)

    def _key(self, e) -> None:
        k = e.GetKeyCode()
        step = {wx.WXK_LEFT: -1, wx.WXK_RIGHT: 1, wx.WXK_UP: -self.cols(), wx.WXK_DOWN: self.cols()}.get(k)
        if step is not None and self.rows:
            i = min(len(self.rows) - 1, max(0, self.anchor + step)) if self.anchor >= 0 else 0
            self.anchor = i
            self.sel = {self.rows[i].id}
            top = (i // self.cols()) * self.H
            _x, vy = self.GetViewStart()
            vh = self.GetClientSize().height
            if top < vy * 20 or top + self.H > vy * 20 + vh:
                self.Scroll(0, max(0, (top - vh // 2) // 20))
            self.Refresh()
            self.owner.on_select()
            return
        if k in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
            self.owner.on_activate()
            return
        if k == ord("A") and e.ControlDown():
            self.sel = {c.id for c in self.rows}
            self.Refresh()
            self.owner.on_select()
            return
        if k == wx.WXK_TAB:
            self.Navigate(wx.NavigationKeyEvent.IsForward if not e.ShiftDown() else wx.NavigationKeyEvent.IsBackward)
            return
        self.owner.on_key(e)

    def _paint(self, _e) -> None:
        dc = wx.AutoBufferedPaintDC(self)
        bg = theme.manager.color("theme_base_color", wx.SYS_COLOUR_WINDOW)
        fg = theme.manager.color("theme_text_color", wx.SYS_COLOUR_WINDOWTEXT)
        dc.SetBackground(wx.Brush(bg))
        dc.Clear()
        self.DoPrepareDC(dc)
        if not self.rows:
            dc.SetTextForeground(wx.Colour("#888888"))
            dc.DrawText(self.owner.empty_text(), 20, 20)
            return
        cols = self.cols()
        _x, vy = self.GetViewStart()
        first = max(0, (vy * 20) // self.H) * cols
        last = min(len(self.rows), first + (self.GetClientSize().height // self.H + 2) * cols)
        hl = theme.manager.color("theme_selected_bg_color", wx.SYS_COLOUR_HIGHLIGHT)
        hlt = theme.manager.color("theme_selected_fg_color", wx.SYS_COLOUR_HIGHLIGHTTEXT)
        font = self.GetFont()
        small = font.Smaller()
        for i in range(first, last):
            c = self.rows[i]
            x = 4 + (i % cols) * self.W
            y = 4 + (i // cols) * self.H
            selected = c.id in self.sel
            if selected:
                dc.SetPen(wx.TRANSPARENT_PEN)
                dc.SetBrush(wx.Brush(hl))
                dc.DrawRoundedRectangle(x + 2, y + 2, self.W - 4, self.H - 4, 8)
            ix, iy = x + (self.W - self.ICON) // 2, y + 10
            st = self.owner.state_of(c)
            dc.DrawBitmap(self.owner.icons.contact(c, self.ICON, st), ix, iy, True)
            if c.favorite:
                dc.DrawBitmap(icons.bitmap("star-filled", 16, "#f2b01e"), ix - 16, iy - 2, True)
            if c.primary:
                dc.DrawBitmap(icons.endpoint(c.primary, 14), ix - 15, iy + self.ICON - 14, True)
            dc.SetFont(font)
            dc.SetTextForeground(hlt if selected else (wx.Colour("#999999") if c.stale else fg))
            name = wx.Control.Ellipsize(c.name, dc, wx.ELLIPSIZE_END, self.W - 12)
            tw = dc.GetTextExtent(name).width
            dc.DrawText(name, x + (self.W - tw) // 2, iy + self.ICON + 6)
            dc.SetFont(small)
            e = c.primary
            sub = state_label(st)
            if e and e.host:
                sub = f"{e.host}:{e.port}" if e.port else e.host
            ip = geoip.public_ip_text(c)
            if ip and e and e.host not in geoip.public_ips(c) and not e.options.get("fallback"):
                sub = ip
            sub = wx.Control.Ellipsize(sub, dc, wx.ELLIPSIZE_END, self.W - 12)
            tw = dc.GetTextExtent(sub).width
            dc.DrawText(sub, x + (self.W - tw) // 2, iy + self.ICON + 26)
            dc.SetFont(font)
