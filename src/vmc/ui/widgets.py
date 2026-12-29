# Copyright (C) 2026 Lenik <vmcontacts@bodz.net>
# SPDX-License-Identifier: AGPL-3.0-or-later

from __future__ import annotations

import zlib

import wx
import wx.grid as gridlib

from .. import metadata as M
from ..i18n import _
from ..model import VmcError
from . import icons, theme

PALETTE = ("#4c6ef5", "#12b886", "#f76707", "#ae3ec9", "#e64980", "#1098ad", "#f59f00", "#37b24d",
           "#5c7cfa", "#e03131")


def tag_color(tag: str) -> wx.Colour:
    return wx.Colour(PALETTE[zlib.crc32(tag.encode()) % len(PALETTE)])


def blend(a: wx.Colour, b: wx.Colour, t: float) -> wx.Colour:
    return wx.Colour(*(int(x + (y - x) * t) for x, y in zip(a.Get(False), b.Get(False))))


def known_tags(store) -> list:
    tags = {t for c in store.contacts.values() for t in c.tags}
    tags |= {t for g in store.groups.values() for t in g.tags}
    return sorted(tags, key=str.lower)


class TagChip(wx.Panel):
    def __init__(self, parent, tag: str, on_remove=None, muted: bool = False):
        super().__init__(parent)
        self.tag = tag
        self.on_remove = on_remove
        self.muted = muted
        self.hover = False
        self.SetBackgroundStyle(wx.BG_STYLE_PAINT)
        tw, th = self.GetTextExtent(tag)
        self.h = th + 8
        self.w = tw + 18 + (16 if on_remove else 0)
        self.SetMinSize((self.w, self.h))
        self.Bind(wx.EVT_PAINT, self._paint)
        if on_remove:
            self.Bind(wx.EVT_LEFT_UP, self._click)
            self.Bind(wx.EVT_MOTION, self._motion)
            self.Bind(wx.EVT_LEAVE_WINDOW, lambda e: self._set_hover(False))

    def _set_hover(self, on: bool) -> None:
        if on != self.hover:
            self.hover = on
            self.SetCursor(wx.Cursor(wx.CURSOR_HAND if on else wx.CURSOR_ARROW))
            self.Refresh()

    def _motion(self, e) -> None:
        self._set_hover(e.GetX() >= self.w - 20)

    def _click(self, e) -> None:
        if e.GetX() >= self.w - 20:
            wx.CallAfter(self.on_remove, self.tag)

    def _paint(self, _e) -> None:
        dc = wx.AutoBufferedPaintDC(self)
        bg = self.GetParent().GetBackgroundColour()
        dc.SetBackground(wx.Brush(bg))
        dc.Clear()
        gc = wx.GraphicsContext.Create(dc)
        base = wx.Colour("#8a8f98") if self.muted else tag_color(self.tag)
        fill = blend(bg, base, 0.22)
        gc.SetPen(wx.Pen(blend(bg, base, 0.55), 1))
        gc.SetBrush(wx.Brush(fill))
        gc.DrawRoundedRectangle(0.5, 0.5, self.w - 1, self.h - 1, self.h / 2)
        fg = theme.manager.color("theme_text_color", wx.SYS_COLOUR_WINDOWTEXT)
        gc.SetFont(self.GetFont(), fg)
        _tw, th = gc.GetTextExtent(self.tag)[:2]
        gc.DrawText(self.tag, 9, (self.h - th) / 2)
        if self.on_remove:
            cx, cy = self.w - 11, self.h / 2
            if self.hover:
                gc.SetPen(wx.TRANSPARENT_PEN)
                gc.SetBrush(wx.Brush(blend(bg, base, 0.6)))
                gc.DrawEllipse(cx - 7, cy - 7, 14, 14)
            gc.SetPen(wx.Pen(fg, 1))
            gc.StrokeLine(cx - 3, cy - 3, cx + 3, cy + 3)
            gc.StrokeLine(cx - 3, cy + 3, cx + 3, cy - 3)


class TagList(wx.Panel):
    """Read-only row of tag chips."""

    def __init__(self, parent):
        super().__init__(parent)
        self.wrap = wx.WrapSizer(wx.HORIZONTAL)
        self.SetSizer(self.wrap)

    def set_tags(self, tags, inherited=()) -> None:
        self.wrap.Clear(True)
        for t in tags:
            self.wrap.Add(TagChip(self, t), 0, wx.RIGHT | wx.BOTTOM, 4)
        for t in inherited:
            if t not in tags:
                chip = TagChip(self, t, muted=True)
                chip.SetToolTip(_("Inherited from group"))
                self.wrap.Add(chip, 0, wx.RIGHT | wx.BOTTOM, 4)
        self.Show(bool(self.wrap.GetChildren()))
        self.Layout()


class TagInput(wx.Panel):
    """Edits a list of tags as removable chips."""

    def __init__(self, parent, tags=(), suggestions=()):
        super().__init__(parent, style=wx.BORDER_THEME)
        self.tags = list(tags)
        self.suggestions = list(suggestions)
        self.SetBackgroundColour(theme.manager.color("theme_base_color", wx.SYS_COLOUR_WINDOW))
        outer = wx.BoxSizer(wx.HORIZONTAL)
        self.body = wx.Panel(self)
        self.body._vmc_base = True
        self.body.SetBackgroundColour(self.GetBackgroundColour())
        self.wrap = wx.WrapSizer(wx.HORIZONTAL)
        self.body.SetSizer(self.wrap)
        self.entry = wx.TextCtrl(self.body, size=(110, -1), style=wx.TE_PROCESS_ENTER | wx.BORDER_NONE)
        self.entry.SetHint(_("Add tag"))
        outer.Add(self.body, 1, wx.EXPAND | wx.ALL, 4)
        self.more = icons.tool(self, "chevron-down", _("Choose an existing tag"), self._menu, 14)
        outer.Add(self.more, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 4)
        self.SetSizer(outer)
        self.entry.Bind(wx.EVT_TEXT_ENTER, lambda e: self.commit())
        self.entry.Bind(wx.EVT_TEXT, self._text)
        self.entry.Bind(wx.EVT_KEY_DOWN, self._key)
        self.entry.Bind(wx.EVT_KILL_FOCUS, self._blur)
        self.body.Bind(wx.EVT_LEFT_DOWN, lambda e: self.entry.SetFocus())
        self.Bind(wx.EVT_SIZE, self._size)
        self._width = 0
        self._rebuild()

    def _rebuild(self) -> None:
        for chip in [c for c in self.body.GetChildren() if isinstance(c, TagChip)]:
            self.wrap.Detach(chip)
            chip.Destroy()
        self.wrap.Detach(self.entry)
        for t in self.tags:
            self.wrap.Add(TagChip(self.body, t, self.remove), 0, wx.RIGHT | wx.BOTTOM, 4)
        self.wrap.Add(self.entry, 1, wx.ALIGN_CENTER_VERTICAL | wx.BOTTOM, 4)
        self.more.Show(bool(self._available()))
        self._fit()

    def _fit(self) -> None:
        width = self.GetClientSize().width
        if width > 50:
            inner = width - 8 - (self.more.GetBestSize().width + 4 if self.more.IsShown() else 0)
            self.wrap.SetDimension(0, 0, inner, 10000)
            h = self.wrap.CalcMin().height
        else:
            h = self.entry.GetBestSize().height + 4
        h = max(h, self.entry.GetBestSize().height + 4) + 10
        if self.GetMinSize().height != h:
            self.SetMinSize((200, h))
            if self.IsShownOnScreen():
                top = wx.GetTopLevelParent(self)
                if top:
                    top.Layout()
                parent = self.GetParent()
                while parent and parent is not top:
                    parent.Layout()
                    parent = parent.GetParent()
        self.Layout()
        self.body.Layout()

    def _size(self, e) -> None:
        e.Skip()
        w = e.GetSize().width
        if w != self._width:
            self._width = w
            wx.CallAfter(lambda: self and self._fit())

    def _available(self) -> list:
        return [t for t in self.suggestions if t not in self.tags]

    def add(self, text: str) -> None:
        changed = False
        for t in text.replace("，", ",").split(","):
            t = t.strip()
            if t and t not in self.tags:
                self.tags.append(t)
                changed = True
        if changed:
            self._rebuild()

    def remove(self, tag: str) -> None:
        if self and tag in self.tags:
            self.tags.remove(tag)
            self._rebuild()

    def commit(self) -> None:
        text = self.entry.GetValue()
        if text:
            self.entry.ChangeValue("")
            self.add(text)

    def _text(self, e) -> None:
        v = self.entry.GetValue()
        if "," in v or "，" in v:
            parts = v.replace("，", ",").split(",")
            self.entry.ChangeValue(parts[-1].lstrip())
            self.entry.SetInsertionPointEnd()
            self.add(",".join(parts[:-1]))

    def _key(self, e) -> None:
        k = e.GetKeyCode()
        if k == wx.WXK_BACK and not self.entry.GetValue() and self.tags:
            self.remove(self.tags[-1])
            return
        if k == wx.WXK_TAB and self.entry.GetValue().strip():
            self.commit()
            return
        if k == wx.WXK_DOWN and self._available():
            self._menu()
            return
        e.Skip()

    def _blur(self, e) -> None:
        self.commit()
        e.Skip()

    def _menu(self) -> None:
        q = self.entry.GetValue().strip().lower()
        items = [t for t in self._available() if q in t.lower()][:40]
        if not items:
            return
        m = wx.Menu()
        for t in items:
            item = wx.MenuItem(m, wx.ID_ANY, t)
            item.SetBitmap(icons.bitmap("tag", 16, tag_color(t)))
            m.Append(item)
            self.Bind(wx.EVT_MENU, lambda e, t=t: (self.entry.ChangeValue(""), self.add(t)), item)
        self.PopupMenu(m, (0, self.GetSize().height))
        m.Destroy()

    def value(self) -> list:
        self.commit()
        return list(self.tags)


class MetadataTable(wx.Panel):
    """Editable table of metadata properties."""

    def __init__(self, parent, data: dict, inherited=None):
        super().__init__(parent)
        self.inherited = dict(inherited or {})
        root = wx.BoxSizer(wx.VERTICAL)
        self.grid = g = gridlib.Grid(self)
        g.CreateGrid(0, 4)
        for i, (label, w) in enumerate(((_("Property"), 170), (_("Value"), 190), (_("Decoded"), 200),
                                        (_("Key"), 110))):
            g.SetColLabelValue(i, label)
            g.SetColSize(i, w)
        g.SetRowLabelSize(0)
        g.SetColLabelAlignment(wx.ALIGN_LEFT, wx.ALIGN_CENTER)
        g.EnableDragRowSize(False)
        g.SetDefaultRowSize(26, True)
        base = theme.manager.color("theme_base_color", wx.SYS_COLOUR_WINDOW)
        text = theme.manager.color("theme_text_color", wx.SYS_COLOUR_WINDOWTEXT)
        bg = theme.manager.color("theme_bg_color", wx.SYS_COLOUR_BTNFACE)
        g.SetDefaultCellBackgroundColour(base)
        g.SetDefaultCellTextColour(text)
        g.SetDefaultCellAlignment(wx.ALIGN_LEFT, wx.ALIGN_CENTER)
        g.SetLabelBackgroundColour(bg)
        g.SetLabelTextColour(theme.manager.color("theme_fg_color", wx.SYS_COLOUR_WINDOWTEXT))
        g.SetGridLineColour(blend(base, text, 0.15))
        g.SetBackgroundColour(base)
        attr = gridlib.GridCellAttr()
        attr.SetReadOnly(True)
        attr.SetTextColour(blend(base, text, 0.65))
        g.SetColAttr(2, attr)
        attr = gridlib.GridCellAttr()
        attr.SetReadOnly(True)
        attr.SetTextColour(blend(base, text, 0.5))
        g.SetColAttr(3, attr)
        self.keys: list = []
        for k, v in data.items():
            self._append(k, str(v))
        for k, v in self.inherited.items():
            if k not in data:
                self._append(k, str(v), True)
        g.SetDefaultCellOverflow(False)
        g.Bind(wx.EVT_SIZE, self._size)
        g.Bind(gridlib.EVT_GRID_CELL_CHANGED, self._changed)
        g.Bind(gridlib.EVT_GRID_EDITOR_CREATED, self._editor)
        root.Add(g, 1, wx.EXPAND)
        row = wx.BoxSizer(wx.HORIZONTAL)
        row.Add(icons.button(self, _("Add"), "plus", self.add), 0, wx.RIGHT, 6)
        row.Add(icons.button(self, _("Remove"), "trash", self.remove), 0, wx.RIGHT, 6)
        root.Add(row, 0, wx.TOP, 8)
        self.SetSizer(root)

    def _size(self, e) -> None:
        e.Skip()
        w = self.grid.GetClientSize().width - 4
        if w > 300:
            for i, share in enumerate((0.25, 0.27, 0.32, 0.16)):
                self.grid.SetColSize(i, int(w * share))

    def _append(self, key: str, value: str, inherited: bool = False) -> int:
        g = self.grid
        r = g.GetNumberRows()
        g.AppendRows(1)
        self.keys.append(None if inherited else key)
        g.SetCellValue(r, 0, M.label(key) if key else "")
        g.SetCellValue(r, 1, value)
        g.SetCellValue(r, 2, M.decode(key, value) if key else "")
        g.SetCellValue(r, 3, key)
        if inherited:
            for c in range(4):
                g.SetReadOnly(r, c)
                g.SetCellTextColour(r, c, wx.Colour("#8a8f98"))
            g.SetCellValue(r, 2, _("{value} (from group)").format(value=M.decode(key, value)))
        return r

    def _editor(self, e) -> None:
        ctrl = e.GetControl()
        if e.GetCol() == 0 and isinstance(ctrl, wx.TextCtrl):
            ctrl.AutoComplete(M.choices())
        e.Skip()

    def _changed(self, e) -> None:
        r = e.GetRow()
        if self.keys[r] is None:
            return
        g = self.grid
        if e.GetCol() == 0:
            key = M.key_for(g.GetCellValue(r, 0))
            self.keys[r] = key
            g.SetCellValue(r, 0, M.label(key) if key else "")
            g.SetCellValue(r, 3, key)
        key = self.keys[r]
        g.SetCellValue(r, 2, M.decode(key, g.GetCellValue(r, 1)) if key else "")

    def add(self) -> None:
        self.grid.SaveEditControlValue()
        r = self._append("", "")
        self.grid.SetGridCursor(r, 0)
        self.grid.MakeCellVisible(r, 0)
        self.grid.SetFocus()
        self.grid.EnableCellEditControl()

    def remove(self) -> None:
        g = self.grid
        g.SaveEditControlValue()
        rows = set(g.GetSelectedRows())
        for tl, br in zip(g.GetSelectionBlockTopLeft(), g.GetSelectionBlockBottomRight()):
            rows |= set(range(tl[0], br[0] + 1))
        if not rows and g.GetNumberRows():
            rows = {g.GetGridCursorRow()}
        for r in sorted(rows, reverse=True):
            if 0 <= r < len(self.keys) and self.keys[r] is not None:
                g.DeleteRows(r)
                del self.keys[r]

    def value(self) -> dict:
        g = self.grid
        g.SaveEditControlValue()
        g.DisableCellEditControl()
        out = {}
        for r, key in enumerate(self.keys):
            if key is None:
                continue
            val = g.GetCellValue(r, 1).strip()
            if not key:
                if val:
                    raise VmcError(_("A metadata property name is missing."))
                continue
            if key in out:
                raise VmcError(_("Duplicate metadata property: {name}").format(name=M.label(key)))
            out[key] = val
        return out


class PropertyView(wx.ListCtrl):
    """Read-only two-column table of properties."""

    def __init__(self, parent):
        super().__init__(parent, style=wx.LC_REPORT | wx.LC_SINGLE_SEL | wx.LC_HRULES | wx.BORDER_NONE)
        self.images = icons.ImageSet(16)
        self.AssignImageList(self.images.list, wx.IMAGE_LIST_SMALL)
        self.InsertColumn(0, _("Property"), width=120)
        self.InsertColumn(1, _("Value"), width=180)
        self.rows: list = []
        self.Bind(wx.EVT_SIZE, self._size)
        self.Bind(wx.EVT_MOTION, self._tip)
        self.Bind(wx.EVT_LIST_ITEM_RIGHT_CLICK, self._menu)
        self._hover = -1

    def set_rows(self, rows) -> None:
        """rows: (icon, label, value, raw)"""
        self.rows = list(rows)
        self.Freeze()
        self.DeleteAllItems()
        for i, (name, label, value, _raw) in enumerate(self.rows):
            self.InsertItem(i, label, self.images.get(name))
            self.SetItem(i, 1, str(value))
        self.Thaw()
        self._fit()

    def _fit(self) -> None:
        w = self.GetClientSize().width
        if w > 100:
            dc = wx.ClientDC(self)
            dc.SetFont(self.GetFont())
            best = 120
            for _n, label, _v, _raw in self.rows:
                best = max(best, dc.GetTextExtent(str(label)).width + 40)
            first = min(max(best, 160), max(220, int(w * 0.55)), max(120, w - 80))
            self.SetColumnWidth(0, first)
            self.SetColumnWidth(1, w - first - 2)

    def _size(self, e) -> None:
        e.Skip()
        self._fit()

    def _tip(self, e) -> None:
        i, _f = self.HitTest(e.GetPosition())
        if i != self._hover:
            self._hover = i
            if 0 <= i < len(self.rows):
                _n, label, value, raw = self.rows[i]
                tip = f"{label}: {value}"
                if raw not in (None, "") and str(raw) != str(value):
                    tip += f"\n{raw}"
                self.SetToolTip(tip)
            else:
                self.UnsetToolTip()
        e.Skip()

    def _menu(self, e) -> None:
        i = e.GetIndex()
        if not 0 <= i < len(self.rows):
            return
        _n, _l, value, raw = self.rows[i]
        m = wx.Menu()
        icons.menu_item(self, m, _("Copy value"), lambda: copy_text(str(value)), "copy")
        if raw not in (None, "") and str(raw) != str(value):
            icons.menu_item(self, m, _("Copy raw value"), lambda: copy_text(str(raw)), "copy")
        self.PopupMenu(m)
        m.Destroy()


def copy_text(text: str) -> None:
    if wx.TheClipboard.Open():
        wx.TheClipboard.SetData(wx.TextDataObject(text))
        wx.TheClipboard.Close()
