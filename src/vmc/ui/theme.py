# Copyright (C) 2026 Lenik <vmcontacts@bodz.net>
# SPDX-License-Identifier: AGPL-3.0-or-later

from __future__ import annotations

import ctypes
import logging
from typing import Optional

import wx

from .. import themes
from ..i18n import N_, _

log = logging.getLogger(__name__)

GROUP_LABELS = {"Persona": N_("Persona"), "Vibe": N_("Vibe"), "Festival": N_("Festival"), "Country": N_("Country")}

# Extra rules so widgets the generated theme leaves out follow its palette.
_EXTRA = """
button, entry, spinbutton, combobox button, toolbar, menubar, statusbar, notebook > header,
treeview.view header button, scrollbar, scrollbar trough, check, radio, progressbar trough {
  background-image: none;
  box-shadow: none;
  text-shadow: none;
}
toolbar, statusbar, paned, scrolledwindow, viewport, notebook, notebook > stack {
  background-color: @theme_bg_color;
  color: @theme_fg_color;
}
spinbutton, combobox {
  background-color: @theme_base_color;
  color: @theme_text_color;
  border-color: @borders;
}
button:disabled, entry:disabled, label:disabled {
  color: @insensitive_fg_color;
}
button:disabled {
  background-color: @insensitive_bg_color;
}
check, radio {
  background-color: @theme_base_color;
  border-color: @borders;
  color: @theme_text_color;
}
check:checked, radio:checked {
  background-color: @accent_color;
  color: @theme_base_color;
}
treeview.view header button {
  background-color: @theme_unfocused_bg_color;
  color: @theme_fg_color;
  border-color: @borders;
}
treeview header button, treeview.view header button label, header button label {
  color: @theme_fg_color;
}
treeview.view:selected, treeview.view:selected:focus {
  background-color: @theme_selected_bg_color;
  color: @theme_selected_fg_color;
}
scrollbar, scrollbar trough {
  background-color: @theme_bg_color;
}
paned > separator {
  background-color: @borders;
}
treeview:selected, treeview:selected:focus, treeview.view:selected:backdrop,
row:selected, row:selected:focus, flowboxchild:selected, iconview:selected {
  background-color: @theme_selected_bg_color;
  color: @theme_selected_fg_color;
}
menuitem {
  color: @theme_fg_color;
}
menuitem:hover {
  color: @theme_selected_fg_color;
}
"""


class _Gtk:
    def __init__(self) -> None:
        self.lib = ctypes.CDLL("libgtk-3.so.0")
        lib = self.lib
        lib.gtk_css_provider_new.restype = ctypes.c_void_p
        lib.gdk_screen_get_default.restype = ctypes.c_void_p
        lib.gtk_css_provider_load_from_data.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_ssize_t, ctypes.c_void_p]
        lib.gtk_style_context_add_provider_for_screen.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint]
        lib.gtk_style_context_remove_provider_for_screen.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        self.gobject = ctypes.CDLL("libgobject-2.0.so.0")
        self.gobject.g_object_unref.argtypes = [ctypes.c_void_p]
        self.provider = None

    def set(self, css: Optional[str]) -> None:
        screen = self.lib.gdk_screen_get_default()
        if self.provider:
            self.lib.gtk_style_context_remove_provider_for_screen(screen, self.provider)
            self.gobject.g_object_unref(self.provider)
            self.provider = None
        if css:
            p = self.lib.gtk_css_provider_new()
            self.lib.gtk_css_provider_load_from_data(p, css.encode(), -1, None)
            # GTK_STYLE_PROVIDER_PRIORITY_APPLICATION
            self.lib.gtk_style_context_add_provider_for_screen(screen, p, 600)
            self.provider = p


class ThemeManager:
    def __init__(self) -> None:
        self.current: Optional[themes.Theme] = None
        self._gtk = None

    def apply(self, tid: str) -> None:
        t = themes.find(tid)
        if "gtk3" not in wx.PlatformInfo:
            self.current = t
            return
        if self._gtk is None:
            if t is None:
                return
            try:
                self._gtk = _Gtk()
            except OSError as e:
                log.warning("cannot load GTK: %s", e)
                return
        try:
            self._gtk.set(t.path.read_text(encoding="utf-8", errors="replace") + _EXTRA if t else None)
            self.current = t
        except OSError as e:
            log.warning("cannot apply theme %s: %s", tid, e)
            self.current = None

    def color(self, key: str, system: int) -> wx.Colour:
        if self.current and key in self.current.colors:
            return wx.Colour(self.current.colors[key])
        return wx.SystemSettings.GetColour(system)

    def restyle(self, win) -> None:
        """wx caches colours per widget, so push the palette into the tree."""
        bg = self.color("theme_bg_color", wx.SYS_COLOUR_BTNFACE)
        fg = self.color("theme_fg_color", wx.SYS_COLOUR_WINDOWTEXT)
        base = self.color("theme_base_color", wx.SYS_COLOUR_WINDOW)
        text = self.color("theme_text_color", wx.SYS_COLOUR_WINDOWTEXT)
        self._walk(win, bg, fg, base, text)
        from . import icons

        icons.retheme(win)

    def _walk(self, w, bg, fg, base, text) -> None:
        if isinstance(w, wx.SplitterWindow):
            w.SetBackgroundColour(self.color("borders", wx.SYS_COLOUR_BTNFACE))
            w.SetForegroundColour(fg)
        elif isinstance(w, (wx.TextCtrl, wx.ListBox, wx.TreeCtrl, wx.ListCtrl, wx.Choice)) or \
                w.__class__.__name__ in ("ListView", "IconView", "TagInput", "FileGrid") or \
                getattr(w, "_vmc_base", False):
            w.SetBackgroundColour(base)
            w.SetForegroundColour(text)
        elif isinstance(w, (wx.Frame, wx.Dialog, wx.Panel, wx.ToolBar, wx.StatusBar,
                            wx.StaticText, wx.CheckBox, wx.Notebook)):
            w.SetBackgroundColour(bg)
            w.SetForegroundColour(fg)
        for child in w.GetChildren():
            self._walk(child, bg, fg, base, text)
        w.Refresh()


manager = ThemeManager()


def label(t: themes.Theme) -> str:
    return f"{t.name} ({_('Dark') if t.dark else _('Light')})"


class ThemeDialog(wx.Dialog):
    """Previews vibe-themes live while browsing the list."""

    def __init__(self, parent, current: str, preview):
        super().__init__(parent, title=_("Theme"), size=(460, 560),
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.preview = preview
        self.original = current
        self.all = themes.discover()
        root = wx.BoxSizer(wx.VERTICAL)
        self.filter = wx.SearchCtrl(self)
        self.filter.SetDescriptiveText(_("Filter themes"))
        root.Add(self.filter, 0, wx.EXPAND | wx.ALL, 10)
        self.list = wx.ListBox(self)
        root.Add(self.list, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, 10)
        self.swatch = wx.Panel(self, size=(-1, 28))
        self.swatch.SetBackgroundStyle(wx.BG_STYLE_PAINT)
        self.swatch.Bind(wx.EVT_PAINT, self._paint)
        root.Add(self.swatch, 0, wx.EXPAND | wx.ALL, 10)
        root.Add(self.CreateStdDialogButtonSizer(wx.OK | wx.CANCEL), 0, wx.EXPAND | wx.ALL, 10)
        self.SetSizer(root)
        from .common import escape_closes
        escape_closes(self)
        self.filter.Bind(wx.EVT_TEXT, lambda e: self._fill())
        self.list.Bind(wx.EVT_LISTBOX, lambda e: self._pick())
        self.list.Bind(wx.EVT_LISTBOX_DCLICK, lambda e: self.EndModal(wx.ID_OK))
        self.chosen = current
        self._fill()

    def _fill(self) -> None:
        q = self.filter.GetValue().strip().lower()
        self.ids = [""]
        items = [_("System default")]
        for t in self.all:
            g = _(GROUP_LABELS.get(t.group, t.group))
            text = f"{g}: {label(t)}"
            if q and q not in text.lower() and q not in t.id:
                continue
            self.ids.append(t.id)
            items.append(text)
        self.list.Set(items)
        if self.chosen in self.ids:
            self.list.SetSelection(self.ids.index(self.chosen))

    def _pick(self) -> None:
        i = self.list.GetSelection()
        if i >= 0:
            self.chosen = self.ids[i]
            self.preview(self.chosen)
            manager.restyle(self)
            self.swatch.Refresh()

    def _paint(self, _e) -> None:
        dc = wx.AutoBufferedPaintDC(self.swatch)
        w, h = self.swatch.GetClientSize()
        keys = (("theme_bg_color", wx.SYS_COLOUR_BTNFACE), ("theme_base_color", wx.SYS_COLOUR_WINDOW),
                ("theme_selected_bg_color", wx.SYS_COLOUR_HIGHLIGHT), ("accent_color", wx.SYS_COLOUR_HIGHLIGHT),
                ("theme_fg_color", wx.SYS_COLOUR_WINDOWTEXT))
        dc.SetPen(wx.TRANSPARENT_PEN)
        step = w // len(keys) + 1
        for i, (k, s) in enumerate(keys):
            dc.SetBrush(wx.Brush(manager.color(k, s)))
            dc.DrawRectangle(i * step, 0, step, h)
