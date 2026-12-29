# Copyright (C) 2026 Lenik <vmcontacts@bodz.net>
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tabler icons tinted to match the current theme."""

from __future__ import annotations

import wx

from ..app import resource_dir
from ..model import CONNECTED, OFFLINE, ONLINE, STOPPED, UNKNOWN
from . import theme

_DIR = resource_dir() / "tabler"
_SVG: dict = {}
_CACHE: dict = {}

PROTOCOL = {
    "ssh": "terminal-2", "rdp": "device-desktop", "vnc": "screen-share", "tigervnc": "screen-share",
    "spice": "app-window", "docker": "brand-docker", "web": "browser", "custom": "code",
}
STATE = {
    ONLINE: "circle-check", OFFLINE: "circle-x", STOPPED: "circle-minus", UNKNOWN: "help-circle",
    CONNECTED: "plug-connected",
}
OS = {
    "linux": "terminal-2", "windows": "brand-windows", "macos": "brand-apple", "bsd": "brand-open-source",
    "container": "brand-docker", "other": "device-desktop",
}
PROVIDER = {"aws": "brand-aws", "aliyun": "cloud", "gcp": "brand-google", "docker": "brand-docker", "proxmox": "server-cog",
            "openstack": "stack-2", "wireguard": "shield-lock"}
HOP = {"ssh": "terminal-2", "http": "world", "socks5": "arrows-left-right"}
GROUP = {
    "folder": "folder", "site": "building", "datacenter": "building-factory-2", "rack": "server-2",
    "cluster": "topology-star-3", "cloud": "cloud", "network": "network", "environment": "layers-intersect",
    "project": "briefcase", "team": "users", "service": "api",
}
POWER = {"start": "player-play", "stop": "player-stop", "reboot": "reload"}


def _hex(color) -> str:
    if color is None:
        color = theme.manager.color("theme_fg_color", wx.SYS_COLOUR_WINDOWTEXT)
    elif isinstance(color, str):
        color = wx.Colour(color)
    return "#%02x%02x%02x" % (color.Red(), color.Green(), color.Blue())


def bitmap(name: str, size: int = 16, color=None) -> wx.Bitmap:
    col = _hex(color)
    key = (name, size, col)
    bmp = _CACHE.get(key)
    if bmp is not None:
        return bmp
    svg = _SVG.get(name)
    if svg is None:
        try:
            svg = (_DIR / f"{name}.svg").read_text(encoding="utf-8")
        except OSError:
            try:
                from ..app import resource_dir
                svg = (resource_dir() / f"{name}.svg").read_text(encoding="utf-8")
            except OSError:
                svg = ""
        _SVG[name] = svg
    bmp = None
    if svg and hasattr(wx, "BitmapBundle"):
        data = svg.replace("currentColor", col).encode()
        bmp = wx.BitmapBundle.FromSVG(data, wx.Size(size, size)).GetBitmap(wx.Size(size, size))
    if bmp is None or not bmp.IsOk():
        bmp = wx.ArtProvider.GetBitmap(wx.ART_MISSING_IMAGE, wx.ART_OTHER, (size, size))
    _CACHE[key] = bmp
    return bmp


def icon(name: str, size: int = 16, color=None) -> wx.Icon:
    i = wx.Icon()
    i.CopyFromBitmap(bitmap(name, size, color))
    return i


def os_bitmap(os_name: str, size: int = 16) -> wx.Bitmap:
    from ..app import resource_dir

    path = resource_dir() / f"{os_name}.svg"
    if path.is_file() and hasattr(wx, "BitmapBundle"):
        bmp = wx.BitmapBundle.FromSVGFile(str(path), wx.Size(size, size)).GetBitmap(wx.Size(size, size))
        if bmp and bmp.IsOk():
            return bmp
    return bitmap(OS.get(os_name, "device-desktop"), size)


def protocol(pid: str, size: int = 16) -> wx.Bitmap:
    return bitmap(PROTOCOL.get(pid, "plug"), size)


def endpoint(e, size: int = 16) -> wx.Bitmap:
    if e.options.get("provider_extra") == "console":
        return bitmap("terminal", size)
    return protocol(e.protocol, size)


def button(parent, label: str, name: str, fn=None, style: int = 0, id=wx.ID_ANY) -> wx.Button:
    b = wx.Button(parent, id, label, style=style)
    decorate(b, name)
    if fn is not None:
        b.Bind(wx.EVT_BUTTON, lambda e: fn())
    return b


def decorate(b, name: str, color=None):
    b._vmc_icon = (name, color)
    b.SetBitmap(bitmap(name, 16, color))
    b.SetBitmapMargins(4, 0)
    return b


def tool(parent, name: str, tip: str, fn=None, size: int = 18) -> wx.BitmapButton:
    b = wx.BitmapButton(parent, bitmap=bitmap(name, size), size=(size + 10, size + 10), style=wx.BORDER_NONE)
    b._vmc_icon = (name, None, size)
    b.SetToolTip(tip)
    if fn is not None:
        b.Bind(wx.EVT_BUTTON, lambda e: fn())
    return b


def menu_item(owner, menu, label: str, fn, name: str = "", accel: str = "", enabled: bool = True):
    item = wx.MenuItem(menu, wx.ID_ANY, f"{label}\t{accel}" if accel else label)
    if name:
        item.SetBitmap(bitmap(name, 16))
    menu.Append(item)
    item.Enable(enabled)
    owner.Bind(wx.EVT_MENU, lambda e: fn(), item)
    return item


def submenu(menu, sub, label: str, name: str):
    item = wx.MenuItem(menu, wx.ID_ANY, label, subMenu=sub)
    item.SetBitmap(bitmap(name, 16))
    menu.Append(item)
    return item


def notebook(parent, names) -> wx.Notebook:
    nb = wx.Notebook(parent)
    il = wx.ImageList(16, 16)
    for n in names:
        il.Add(bitmap(n, 16))
    nb.AssignImageList(il)
    return nb


def page(nb, win, title: str) -> None:
    nb.AddPage(win, title, imageId=nb.GetPageCount())


class ImageSet:
    """An image list that adds icons on demand."""

    def __init__(self, size: int = 16):
        self.size = size
        self.list = wx.ImageList(size, size)
        self.index: dict = {}

    def get(self, name: str, color=None) -> int:
        key = (name, _hex(color))
        i = self.index.get(key)
        if i is None:
            bmp = os_bitmap(name, self.size) if name and (resource_dir() / f"{name}.svg").is_file() else bitmap(name, self.size, color)
            i = self.index[key] = self.list.Add(bmp)
        return i

    def add(self, key, bmp) -> int:
        i = self.index.get(key)
        if i is None:
            i = self.index[key] = self.list.Add(bmp)
        return i


def retheme(win) -> None:
    spec = getattr(win, "_vmc_icon", None)
    if spec:
        size = spec[2] if len(spec) > 2 else 16
        win.SetBitmap(bitmap(spec[0], size, spec[1]))
    for child in win.GetChildren():
        retheme(child)
