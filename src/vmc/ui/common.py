# Copyright (C) 2026 Lenik <vmcontacts@bodz.net>
# SPDX-License-Identifier: AGPL-3.0-or-later

from __future__ import annotations

import time
from pathlib import Path

import wx
import wx.adv

from ..app import resource_dir
from ..i18n import N_, _
from ..distro import family as os_family
from ..distro import label as distro_label
from ..model import CONNECTED, OFFLINE, ONLINE, STOPPED, UNKNOWN, VmcError

STATE_COLORS = {
    ONLINE: "#22a559",
    OFFLINE: "#d64545",
    STOPPED: "#d99a1e",
    UNKNOWN: "#9aa0a6",
    CONNECTED: "#2f80ed",
}
STATE_LABELS = {
    ONLINE: N_("Online"),
    OFFLINE: N_("Offline"),
    STOPPED: N_("Stopped"),
    UNKNOWN: N_("Unknown"),
    CONNECTED: N_("Connected"),
}
OS_LABELS = {
    "linux": "Linux",
    "windows": "Windows",
    "macos": "macOS",
    "bsd": "BSD",
    "container": N_("Container"),
    "other": N_("Other"),
}
PROTO_LABELS = {"web": N_("Web console"), "custom": N_("Custom command")}
HOP_LABELS = {"ssh": N_("SSH jump"), "http": N_("HTTP proxy"), "socks5": N_("SOCKS5 proxy")}


def state_label(s: str) -> str:
    return _(STATE_LABELS.get(s, s))


def os_label(s: str) -> str:
    if s in OS_LABELS:
        return _(OS_LABELS[s])
    return distro_label(s)


def proto_label(p) -> str:
    return _(PROTO_LABELS.get(p.id, p.label))


def hop_label(h) -> str:
    return _(HOP_LABELS.get(h.id, h.label))


def fmt_time(t) -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t)) if t else ""


def fmt_duration(sec: float) -> str:
    sec = int(max(0, sec))
    h, r = divmod(sec, 3600)
    m, s = divmod(r, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def error(parent, msg) -> None:
    wx.MessageBox(str(msg), "vmcontacts", wx.OK | wx.ICON_ERROR, parent)


def confirm(parent, msg: str) -> bool:
    return wx.MessageBox(msg, "vmcontacts", wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION, parent) == wx.YES


def later(win, ms: int, fn) -> None:
    def run():
        if win:
            fn()

    wx.CallLater(ms, run)


def background(app, fn, on_done=None, on_error=None):
    """Run fn off the UI thread and deliver the result on it."""

    def finished(fut):
        exc = fut.exception()
        if exc is not None:
            if on_error:
                wx.CallAfter(on_error, exc)
        elif on_done:
            wx.CallAfter(on_done, fut.result())

    return app.worker.run(fn, done=finished)


def as_icon(bmp: wx.Bitmap) -> wx.Icon:
    icon = wx.Icon()
    icon.CopyFromBitmap(bmp)
    return icon


class Icons:
    def __init__(self, store) -> None:
        self.store = store
        self.dir = resource_dir()
        self.cache: dict = {}
        self.builtin = sorted(p.stem for p in self.dir.glob("*.svg"))

    def _path(self, ref: str, os_name: str) -> Path:
        p = self.store.icon_path(ref) if ref else None
        if p:
            return p
        name = ref[8:] if ref.startswith("builtin:") else os_name
        p = self.dir / f"{name}.svg"
        return p if p.is_file() else self.dir / "other.svg"

    def bitmap(self, ref: str, os_name: str, size: int) -> wx.Bitmap:
        key = (ref, os_name, size)
        bmp = self.cache.get(key)
        if bmp is not None:
            return bmp
        path = self._path(ref, os_name)
        bmp = None
        try:
            if path.suffix.lower() == ".svg":
                if hasattr(wx, "BitmapBundle"):
                    bmp = wx.BitmapBundle.FromSVGFile(str(path), wx.Size(size, size)).GetBitmap(wx.Size(size, size))
            else:
                img = wx.Image(str(path))
                if img.IsOk():
                    w, h = img.GetWidth(), img.GetHeight()
                    k = size / max(w, h)
                    img = img.Scale(max(1, int(w * k)), max(1, int(h * k)), wx.IMAGE_QUALITY_HIGH)
                    if not img.HasAlpha():
                        img.InitAlpha()
                    img = img.Resize((size, size), ((size - img.GetWidth()) // 2, (size - img.GetHeight()) // 2))
                    bmp = wx.Bitmap(img)
        except Exception:
            bmp = None
        if bmp is None or not bmp.IsOk():
            bmp = wx.ArtProvider.GetBitmap(wx.ART_HARDDISK, wx.ART_OTHER, (size, size))
        self.cache[key] = bmp
        return bmp

    def contact(self, c, size: int, state: str = "") -> wx.Bitmap:
        bmp = self.bitmap(c.icon or self.auto(c), c.os, size)
        return tint_state(bmp, state)

    def auto(self, c) -> str:
        if c.os and c.os not in ("linux", "other", ""):
            if (self.dir / f"{c.os}.svg").is_file():
                return f"builtin:{c.os}"
        name = (c.name or "").lower()
        from ..distro import identify
        meta = c.metadata or {}
        guessed = identify(c.os, name, meta.get("image"), meta.get("image_name"), meta.get("os_release"))
        if guessed and (self.dir / f"{guessed}.svg").is_file():
            return f"builtin:{guessed}"
        return ""


def tint_state(bmp: wx.Bitmap, state: str) -> wx.Bitmap:
    """Gray stopped contacts and fade offline ones."""
    from ..model import OFFLINE, STOPPED

    if not bmp or not bmp.IsOk() or state not in (STOPPED, OFFLINE):
        return bmp
    img = bmp.ConvertToImage()
    if not img.IsOk():
        return bmp
    if state == STOPPED:
        img = img.ConvertToGreyscale()
    if state == OFFLINE:
        if not img.HasAlpha():
            img.InitAlpha()
        for y in range(img.GetHeight()):
            for x in range(img.GetWidth()):
                img.SetAlpha(x, y, img.GetAlpha(x, y) // 2)
    out = wx.Bitmap(img)
    return out if out.IsOk() else bmp


class Choice(wx.Choice):
    """A choice control that maps labels to values."""

    def __init__(self, parent, items=(), value=None):
        super().__init__(parent)
        self.values: list = []
        self.set_items(items, value)

    def set_items(self, items, value=None) -> None:
        self.Clear()
        self.values = []
        for v, label in items:
            self.values.append(v)
            self.Append(label)
        self.set(value)

    def set(self, value) -> None:
        if value in self.values:
            self.SetSelection(self.values.index(value))
        elif self.values:
            self.SetSelection(0)

    def get(self):
        i = self.GetSelection()
        return self.values[i] if 0 <= i < len(self.values) else None


class IconChoice(wx.adv.BitmapComboBox):
    """A read-only choice whose entries carry icons."""

    def __init__(self, parent, items=(), value=None):
        super().__init__(parent, style=wx.CB_READONLY)
        self.values: list = []
        for v, label, bmp in items:
            self.values.append(v)
            self.Append(label, bmp)
        self.set(value)

    def set(self, value) -> None:
        if value in self.values:
            self.SetSelection(self.values.index(value))
        elif self.values:
            self.SetSelection(0)

    def get(self):
        i = self.GetSelection()
        return self.values[i] if 0 <= i < len(self.values) else None


def proto_choice(parent, items, value):
    from . import icons

    return IconChoice(parent, [(v, l, icons.protocol(v) if v else icons.bitmap("adjustments-horizontal"))
                               for v, l in items], value)


def os_choice(parent, items, value):
    from . import icons

    return IconChoice(parent, [(v, l, icons.os_bitmap(v))
                               for v, l in items], value)


def group_choice(parent, store, items, value):
    from . import icons

    out = []
    for v, l in items:
        g = store.groups.get(v)
        out.append((v, l, group_bitmap(g) if g else icons.bitmap("circle-minus")))
    return IconChoice(parent, out, value)


def group_bitmap(g, size: int = 16) -> wx.Bitmap:
    from . import icons

    name = "folder-search" if g.query else icons.GROUP.get(g.kind, "folder")
    return icons.bitmap(name, size, g.color or None)


class Form(wx.FlexGridSizer):
    def __init__(self, parent):
        super().__init__(cols=2, vgap=6, hgap=10)
        self.parent = parent
        self.AddGrowableCol(1, 1)

    def row(self, label: str, ctrl, hint: str = ""):
        text = wx.StaticText(self.parent, label=label)
        text.SetMinSize((max(130, text.GetBestSize().width), -1))
        self.Add(text, 0, wx.ALIGN_CENTER_VERTICAL)
        if isinstance(ctrl, wx.CheckBox) or hint:
            box = wx.BoxSizer(wx.HORIZONTAL)
            box.Add(ctrl, 0, wx.ALIGN_CENTER_VERTICAL)
            if hint:
                cap = wx.StaticText(self.parent, label=hint)
                box.Add(cap, 1, wx.ALIGN_CENTER_VERTICAL | wx.LEFT, 8)
            self.Add(box, 1, wx.ALIGN_CENTER_VERTICAL | wx.EXPAND)
        else:
            self.Add(ctrl, 1, wx.EXPAND)
        return ctrl

    def text(self, label: str, value: str = "", style: int = 0):
        return self.row(label, wx.TextCtrl(self.parent, value=str(value or ""), style=style))


class OptionForm(wx.Panel):
    """Builds form fields from a plugin's option schema."""

    def __init__(self, parent, store):
        super().__init__(parent)
        self.store = store
        self.fields: list = []
        self.sizer = wx.BoxSizer(wx.VERTICAL)
        self.SetSizer(self.sizer)

    def build(self, options, values: dict) -> None:
        self.sizer.Clear(True)
        self.fields = []
        form = Form(self)
        for o in options:
            v = values.get(o.key, o.default)
            if o.kind == "bool":
                ctrl = checkbox(self)
                ctrl.SetValue(bool(v))
            elif o.kind == "choice":
                ctrl = Choice(self, [(c, c) for c in o.choices], v)
            elif o.kind == "contact":
                items = [("", _("This computer"))] + sorted(
                    ((c.id, c.name) for c in self.store.contacts.values()
                     if any(e.protocol == "ssh" for e in c.endpoints)), key=lambda x: x[1].lower())
                ctrl = Choice(self, items, v)
            elif o.kind == "int":
                ctrl = spin(self, 0, 1000000, int(v or 0))
            else:
                ctrl = wx.TextCtrl(self, value=str(v or ""))
            form.row(_(o.label), ctrl, _(o.hint) if getattr(o, "hint", "") else "")
            self.fields.append((o, ctrl))
        self.sizer.Add(form, 1, wx.EXPAND)
        self.Layout()
        self.GetParent().Layout()

    def values(self) -> dict:
        out = {}
        for o, ctrl in self.fields:
            v = ctrl.get() if isinstance(ctrl, Choice) else ctrl.GetValue()
            if isinstance(v, str):
                v = v.strip()
            if v != o.default and v not in ("", None):
                out[o.key] = v
            elif v == o.default and o.kind in ("bool", "choice"):
                out[o.key] = v
        return out


class SecretField(wx.Panel):
    """Edits a keyring-backed secret without revealing the stored value."""

    def __init__(self, parent, vault, ref: str = ""):
        super().__init__(parent)
        self.vault = vault
        self.ref = ref
        self.cleared = False
        s = wx.BoxSizer(wx.HORIZONTAL)
        self.text = wx.TextCtrl(self, style=wx.TE_PASSWORD)
        from . import icons

        self.clear = icons.decorate(wx.Button(self, label=_("Clear"), style=wx.BU_EXACTFIT), "x")
        self.clear.Bind(wx.EVT_BUTTON, self._clear)
        s.Add(self.text, 1, wx.EXPAND)
        s.Add(self.clear, 0, wx.LEFT, 4)
        self.SetSizer(s)
        self._hint()

    def _hint(self) -> None:
        if not self.ref or self.cleared:
            hint = _("None")
        elif self.ref.startswith("kdp:"):
            hint = _("Derived by kdp ({salt})").format(salt=self.ref[4:])
        else:
            hint = _("Stored in keyring")
        self.text.SetHint(hint)
        self.clear.Enable(bool(self.ref) and not self.cleared)

    def _clear(self, _e) -> None:
        self.cleared = True
        self.text.SetValue("")
        self._hint()

    def commit(self) -> str:
        val = self.text.GetValue()
        if val:
            return self.vault.put(val)
        return "" if self.cleared else self.ref


def escape_closes(dlg) -> None:
    """Close a dialog when the user presses Escape."""

    def on_char(e):
        if e.GetKeyCode() == wx.WXK_ESCAPE:
            if dlg.IsModal():
                code = dlg.GetEscapeId() if hasattr(dlg, "GetEscapeId") else wx.ID_CANCEL
                if code in (wx.ID_NONE, 0, None):
                    code = wx.ID_CANCEL
                dlg.EndModal(code)
            else:
                dlg.Close()
            return
        e.Skip()

    dlg.Bind(wx.EVT_CHAR_HOOK, on_char)


def checkbox(parent, label: str = "") -> wx.CheckBox:
    ctrl = wx.CheckBox(parent, label=label)
    best = ctrl.GetBestSize()
    width, height = max(best.width, 24), max(best.height, 24)
    ctrl.SetMinSize((width, height))
    if not label:
        ctrl.SetMaxSize((width, height))
    return ctrl


def spin(parent, minimum: int, maximum: int, initial: int) -> wx.SpinCtrl:
    ctrl = wx.SpinCtrl(parent, min=minimum, max=maximum, initial=int(initial))
    best = ctrl.GetBestSize()
    ctrl.SetMinSize((max(best.width, 140), max(best.height, 28)))
    return ctrl


def dialog_buttons(dlg, sizer) -> None:
    from . import icons

    escape_closes(dlg)
    btns = dlg.CreateStdDialogButtonSizer(wx.OK | wx.CANCEL)
    for bid, name in ((wx.ID_OK, "check"), (wx.ID_CANCEL, "x")):
        b = dlg.FindWindow(bid)
        if b is not None:
            icons.decorate(b, name)
    sizer.Add(btns, 0, wx.EXPAND | wx.ALL, 10)


def guarded(dlg, fn) -> None:
    """Bind OK so that validation errors keep the dialog open."""

    def on_ok(_e):
        try:
            fn()
        except (VmcError, ValueError) as e:
            error(dlg, e)
            return
        dlg.EndModal(wx.ID_OK)

    dlg.Bind(wx.EVT_BUTTON, on_ok, id=wx.ID_OK)


def group_items(store, exclude: str = "", root_label: str = "") -> list:
    skip = ({exclude} | store.descendants(exclude)) if exclude else set()
    items = [(g.id, store.group_path(g.id)) for g in store.groups.values() if not g.query and g.id not in skip]
    items.sort(key=lambda x: x[1].lower())
    return [("", root_label or _("(No group)"))] + items


def route_items(store, inherit: bool = True) -> list:
    items = [("", _("Inherit from group") if inherit else _("(None)"))]
    if inherit:
        items.append(("direct", _("Direct connection")))
    items += sorted(((r.id, r.name) for r in store.routes.values()), key=lambda x: x[1].lower())
    return items
