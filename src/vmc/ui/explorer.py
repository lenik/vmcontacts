# Copyright (C) 2026 Lenik <vmcontacts@bodz.net>
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Remote file explorer laid out like the omnishell explorer."""

from __future__ import annotations

import os
import posixpath
import shutil
import tempfile
import time

import wx

from ..i18n import N_, _
from ..metadata import human_bytes
from ..sftp import SudoPasswordError, SFTP, HostKeyError
from . import icons, theme
from .common import as_icon, background, confirm, error
from .widgets import PropertyView, blend, copy_text

KINDS = (
    (("txt", "md", "log", "rst", "adoc"), "file-text", N_("Text"), "#5c7cfa"),
    (("py", "c", "h", "cpp", "hpp", "js", "ts", "go", "rs", "java", "rb", "php", "sh", "bash", "zsh", "lua",
      "pl", "cs", "kt", "swift", "html", "css", "sql"), "file-code", N_("Source code"), "#12b886"),
    (("conf", "cfg", "ini", "json", "yaml", "yml", "toml", "xml", "service", "env"), "file-settings",
     N_("Configuration"), "#868e96"),
    (("zip", "gz", "tgz", "xz", "bz2", "zst", "7z", "rar", "tar", "deb", "rpm", "iso"), "file-zip",
     N_("Archive"), "#f59f00"),
    (("png", "jpg", "jpeg", "gif", "svg", "webp", "bmp", "ico"), "photo", N_("Image"), "#ae3ec9"),
    (("mp3", "wav", "flac", "ogg", "m4a"), "music", N_("Audio"), "#e64980"),
    (("mp4", "mkv", "avi", "mov", "webm"), "movie", N_("Video"), "#e03131"),
    (("pdf",), "file-type-pdf", N_("PDF document"), "#d6336c"),
    (("csv", "xls", "xlsx", "ods"), "file-spreadsheet", N_("Spreadsheet"), "#37b24d"),
)
_EXT = {ext: (icon, label, color) for exts, icon, label, color in KINDS for ext in exts}
FOLDER = "#e0a526"


def kind_of(e):
    if e.is_dir:
        return "folder-filled", _("Folder"), FOLDER
    if e.link:
        return "file-symlink", _("Link"), "#1098ad"
    ext = e.name.rsplit(".", 1)[-1].lower() if "." in e.name[1:] else ""
    if ext in _EXT:
        icon, label, color = _EXT[ext]
        return icon, _(label), color
    if e.mode[:1] == "-" and "x" in e.mode:
        return "terminal", _("Executable"), "#f76707"
    return "file", (_("{ext} file").format(ext=ext.upper()) if ext else _("File")), None


def entry_icon(e, size: int = 16) -> wx.Bitmap:
    icon, _l, color = kind_of(e)
    return icons.bitmap(icon, size, color)


def fmt_mtime(e) -> str:
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(e.time)) if e.time else e.mtime


class Breadcrumb(wx.Panel):
    def __init__(self, parent, on_go, root_label: str = "/"):
        super().__init__(parent)
        self.on_go = on_go
        self.root_label = root_label
        self.path = "/"
        self.root = wx.BoxSizer(wx.HORIZONTAL)
        self.crumbs = wx.Panel(self)
        self.crumbs._vmc_base = True
        self.crumbs.SetBackgroundColour(theme.manager.color("theme_base_color", wx.SYS_COLOUR_WINDOW))
        self.row = wx.BoxSizer(wx.HORIZONTAL)
        self.crumbs.SetSizer(self.row)
        self.edit = wx.TextCtrl(self, style=wx.TE_PROCESS_ENTER)
        self.edit.Hide()
        self.root.Add(self.crumbs, 1, wx.EXPAND)
        self.root.Add(self.edit, 1, wx.EXPAND)
        self.root.Add(icons.tool(self, "pencil", _("Edit path"), self.start_edit, 16), 0,
                      wx.ALIGN_CENTER_VERTICAL | wx.LEFT, 4)
        self.SetSizer(self.root)
        self.crumbs.Bind(wx.EVT_LEFT_DCLICK, lambda e: self.start_edit())
        self.edit.Bind(wx.EVT_TEXT_ENTER, self._enter)
        self.edit.Bind(wx.EVT_KEY_DOWN, self._key)
        self.edit.Bind(wx.EVT_KILL_FOCUS, lambda e: (self._stop(), e.Skip()))

    def set_path(self, path: str) -> None:
        self.path = path
        self.row.Clear(True)
        parts = [p for p in path.split("/") if p]
        cur = "/"
        segs = [("/", "server")]
        for p in parts:
            cur = posixpath.join(cur, p)
            segs.append((cur, None))
        if len(segs) > 7:
            segs = segs[:1] + segs[-6:]
        for i, (target, icon) in enumerate(segs):
            if i:
                sep = wx.StaticBitmap(self.crumbs, bitmap=icons.bitmap("chevron-right", 12, "#8a8f98"))
                self.row.Add(sep, 0, wx.ALIGN_CENTER_VERTICAL)
            label = posixpath.basename(target) or self.root_label
            b = wx.Button(self.crumbs, label=label.replace("&", "&&"), style=wx.BORDER_NONE)
            if icon:
                icons.decorate(b, icon)
            if i == len(segs) - 1:
                b.SetFont(b.GetFont().Bold())
            b.Bind(wx.EVT_BUTTON, lambda e, t=target: wx.CallAfter(self.on_go, t))
            self.row.Add(b, 0, wx.ALIGN_CENTER_VERTICAL)
        self.Layout()
        self.crumbs.Layout()

    def start_edit(self) -> None:
        self.edit.ChangeValue(self.path)
        self.crumbs.Hide()
        self.edit.Show()
        self.Layout()
        self.edit.SetFocus()
        self.edit.SelectAll()

    def _stop(self) -> None:
        if self and self.edit.IsShown():
            self.edit.Hide()
            self.crumbs.Show()
            self.Layout()

    def _enter(self, _e) -> None:
        target = self.edit.GetValue().strip()
        self._stop()
        if target:
            if not target.startswith("/"):
                target = posixpath.join(self.path, target)
            self.on_go(target)

    def _key(self, e) -> None:
        if e.GetKeyCode() == wx.WXK_ESCAPE:
            self._stop()
            return
        e.Skip()


class FileGrid(wx.ScrolledWindow):
    W, H, ICON = 112, 100, 48

    def __init__(self, parent, owner):
        super().__init__(parent, style=wx.VSCROLL | wx.WANTS_CHARS)
        self.owner = owner
        self.rows: list = []
        self.sel: set = set()
        self.anchor = -1
        self.SetBackgroundStyle(wx.BG_STYLE_PAINT)
        self.SetScrollRate(0, 20)
        self.Bind(wx.EVT_PAINT, self._paint)
        self.Bind(wx.EVT_SIZE, lambda e: (self._layout(), self.Refresh(), e.Skip()))
        self.Bind(wx.EVT_LEFT_DOWN, self._click)
        self.Bind(wx.EVT_LEFT_DCLICK, self._dclick)
        self.Bind(wx.EVT_RIGHT_DOWN, self._right)
        self.Bind(wx.EVT_KEY_DOWN, self._key)

    def cols(self) -> int:
        return max(1, (self.GetClientSize().width - 8) // self.W)

    def _layout(self) -> None:
        n = (len(self.rows) + self.cols() - 1) // self.cols()
        self.SetVirtualSize((self.GetClientSize().width, n * self.H + 8))

    def set_rows(self, rows) -> None:
        self.rows = list(rows)
        self.sel &= {e.name for e in self.rows}
        self.anchor = -1
        self._layout()
        self.Refresh()

    def selection(self) -> list:
        return [e for e in self.rows if e.name in self.sel]

    def select(self, names) -> None:
        self.sel = set(names)
        self.Refresh()

    def _hit(self, pos) -> int:
        x, y = self.CalcUnscrolledPosition(pos)
        col, row = (x - 4) // self.W, (y - 4) // self.H
        if x < 4 or y < 4 or col >= self.cols():
            return -1
        i = row * self.cols() + col
        return i if 0 <= i < len(self.rows) else -1

    def _changed(self) -> None:
        self.Refresh()
        self.owner.update_status()

    def _click(self, e) -> None:
        self.SetFocus()
        i = self._hit(e.GetPosition())
        if i < 0:
            self.sel.clear()
        else:
            name = self.rows[i].name
            if e.ControlDown():
                self.sel ^= {name}
                self.anchor = i
            elif e.ShiftDown() and 0 <= self.anchor < len(self.rows):
                a, b = sorted((self.anchor, i))
                self.sel = {r.name for r in self.rows[a:b + 1]}
            else:
                self.sel = {name}
                self.anchor = i
        self._changed()

    def _dclick(self, e) -> None:
        i = self._hit(e.GetPosition())
        if i >= 0:
            self.owner.activate(self.rows[i])

    def _right(self, e) -> None:
        i = self._hit(e.GetPosition())
        if i < 0:
            self.sel.clear()
        elif self.rows[i].name not in self.sel:
            self.sel = {self.rows[i].name}
            self.anchor = i
        self._changed()
        self.owner.context(self)

    def _key(self, e) -> None:
        k = e.GetKeyCode()
        step = {wx.WXK_LEFT: -1, wx.WXK_RIGHT: 1, wx.WXK_UP: -self.cols(), wx.WXK_DOWN: self.cols()}.get(k)
        if step is not None and self.rows and not e.AltDown():
            i = min(len(self.rows) - 1, max(0, self.anchor + step)) if self.anchor >= 0 else 0
            self.anchor = i
            self.sel = {self.rows[i].name}
            top = (i // self.cols()) * self.H
            _x, vy = self.GetViewStart()
            vh = self.GetClientSize().height
            if top < vy * 20 or top + self.H > vy * 20 + vh:
                self.Scroll(0, max(0, (top - vh // 2) // 20))
            self._changed()
            return
        if k in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER) and self.sel:
            self.owner.activate(self.selection()[0])
            return
        if k == wx.WXK_TAB:
            self.Navigate()
            return
        e.Skip()

    def _paint(self, _e) -> None:
        dc = wx.AutoBufferedPaintDC(self)
        bg = theme.manager.color("theme_base_color", wx.SYS_COLOUR_WINDOW)
        fg = theme.manager.color("theme_text_color", wx.SYS_COLOUR_WINDOWTEXT)
        hl = theme.manager.color("theme_selected_bg_color", wx.SYS_COLOUR_HIGHLIGHT)
        hlt = theme.manager.color("theme_selected_fg_color", wx.SYS_COLOUR_HIGHLIGHTTEXT)
        dc.SetBackground(wx.Brush(bg))
        dc.Clear()
        self.DoPrepareDC(dc)
        cols = self.cols()
        _x, vy = self.GetViewStart()
        first = max(0, (vy * 20) // self.H) * cols
        last = min(len(self.rows), first + (self.GetClientSize().height // self.H + 2) * cols)
        dc.SetFont(self.GetFont())
        for i in range(first, last):
            e = self.rows[i]
            x, y = 4 + (i % cols) * self.W, 4 + (i // cols) * self.H
            on = e.name in self.sel
            if on:
                dc.SetPen(wx.TRANSPARENT_PEN)
                dc.SetBrush(wx.Brush(hl))
                dc.DrawRoundedRectangle(x + 2, y + 2, self.W - 4, self.H - 4, 8)
            dc.DrawBitmap(entry_icon(e, self.ICON), x + (self.W - self.ICON) // 2, y + 10, True)
            dc.SetTextForeground(hlt if on else (blend(bg, fg, 0.55) if e.name.startswith(".") else fg))
            name = wx.Control.Ellipsize(e.name, dc, wx.ELLIPSIZE_MIDDLE, self.W - 10)
            dc.DrawText(name, x + (self.W - dc.GetTextExtent(name).width) // 2, y + self.ICON + 18)


class FileList(wx.ListCtrl):
    def __init__(self, parent, owner):
        super().__init__(parent, style=wx.LC_REPORT | wx.LC_VIRTUAL | wx.BORDER_NONE)
        self.owner = owner

    def OnGetItemText(self, i, col):
        return self.owner._text(i, col)

    def OnGetItemImage(self, i):
        return self.owner._image(i)

    def OnGetItemAttr(self, i):
        return self.owner._attr(i)


class _Drop(wx.FileDropTarget):
    def __init__(self, owner):
        super().__init__()
        self.owner = owner

    def OnDropFiles(self, x, y, files):
        wx.CallAfter(self.owner.upload_files, list(files))
        return True


class PropertiesDialog(wx.Dialog):
    def __init__(self, parent, path: str, e):
        super().__init__(parent, title=_("Properties of {name}").format(name=e.name), size=(460, 340),
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        root = wx.BoxSizer(wx.VERTICAL)
        head = wx.BoxSizer(wx.HORIZONTAL)
        head.Add(wx.StaticBitmap(self, bitmap=entry_icon(e, 48)), 0, wx.RIGHT, 12)
        title = wx.StaticText(self, label=e.name, style=wx.ST_ELLIPSIZE_MIDDLE)
        title.SetFont(title.GetFont().Scaled(1.2).Bold())
        head.Add(title, 1, wx.ALIGN_CENTER_VERTICAL)
        root.Add(head, 0, wx.EXPAND | wx.ALL, 12)
        view = PropertyView(self)
        view.set_rows([
            ("folder", _("Location"), posixpath.dirname(path), None),
            ("info-circle", _("Type"), kind_of(e)[1], None),
            ("database", _("Size"), human_bytes(e.size), str(e.size)),
            ("clock", _("Modified"), fmt_mtime(e), None),
            ("lock", _("Permissions"), e.mode, None),
            ("user", _("Owner"), e.owner, None),
            ("users", _("Group"), e.group, None),
        ])
        root.Add(view, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, 12)
        close = icons.decorate(wx.Button(self, wx.ID_CANCEL, _("Close")), "x")
        root.Add(close, 0, wx.ALIGN_RIGHT | wx.ALL, 10)
        self.SetSizer(root)
        from .common import escape_closes
        escape_closes(self)


class TextDialog(wx.Dialog):
    def __init__(self, parent, name: str, text: str, readonly: bool = False):
        super().__init__(parent, title=name, size=(820, 600), style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        root = wx.BoxSizer(wx.VERTICAL)
        style = wx.TE_MULTILINE | wx.TE_DONTWRAP | wx.HSCROLL | (wx.TE_READONLY if readonly else 0)
        self.text = wx.TextCtrl(self, value=text, style=style)
        self.text.SetFont(wx.Font(10, wx.FONTFAMILY_TELETYPE, wx.FONTSTYLE_NORMAL, wx.FONTWEIGHT_NORMAL))
        root.Add(self.text, 1, wx.EXPAND | wx.ALL, 8)
        row = wx.BoxSizer(wx.HORIZONTAL)
        row.AddStretchSpacer()
        row.Add(icons.decorate(wx.Button(self, wx.ID_CANCEL, _("Close")), "x"), 0, wx.RIGHT, 6)
        if not readonly:
            row.Add(icons.decorate(wx.Button(self, wx.ID_OK, _("Save")), "device-floppy"))
        root.Add(row, 0, wx.EXPAND | wx.ALL, 8)
        self.SetSizer(root)
        from .common import escape_closes
        escape_closes(self)


def hexdump(data: bytes) -> str:
    out = []
    for off in range(0, len(data), 16):
        chunk = data[off:off + 16]
        hx = " ".join(f"{b:02x}" for b in chunk)
        tx = "".join(chr(b) if 32 <= b < 127 else "." for b in chunk)
        out.append(f"{off:08x}  {hx:<47}  {tx}")
    return "\n".join(out)


class ExplorerFrame(wx.Frame):
    COLUMNS = (("name", N_("Name"), 280), ("size", N_("Size"), 80), ("type", N_("Type"), 110),
               ("mtime", N_("Modified"), 130), ("mode", N_("Permissions"), 100), ("owner", N_("Owner"), 80))

    def __init__(self, parent, app, contact, root: bool = False):
        title = _("Files on {name} (root)") if root else _("Files on {name}")
        super().__init__(parent, title=title.format(name=contact.name), size=(1160, 700))
        self.app = app
        self.contact = contact
        self.sftp = SFTP(app.sessions, contact, root)
        self.path = ""
        self.home = ""
        self.entries: list = []
        self.rows: list = []
        self.back: list = []
        self.fwd: list = []
        self.clip: list = []
        self.cut = False
        self.hidden = False
        self.sort_key, self.sort_desc = "name", False
        self.gen = 0
        self.busy = 0
        self.nodes: dict = {}
        self.tmp = tempfile.mkdtemp(prefix="vmc-open-")
        self.SetIcon(as_icon(icons.bitmap("folder-open", 32, FOLDER)))
        self._build()
        self._keys()
        self.Bind(wx.EVT_CLOSE, self._close)
        self._start()

    # layout
    def _build(self) -> None:
        tb = self.CreateToolBar(wx.TB_HORIZONTAL | wx.TB_FLAT | wx.TB_NODIVIDER)
        tb.SetToolBitmapSize((20, 20))
        self.tools = {}

        def add(key, icon, label, fn, kind=wx.ITEM_NORMAL):
            t = tb.AddTool(wx.ID_ANY, label, icons.bitmap(icon, 20), shortHelp=label, kind=kind)
            self.Bind(wx.EVT_TOOL, lambda e: fn(), t)
            self.tools[key] = t.GetId()

        add("back", "arrow-left", _("Back"), self.go_back)
        add("fwd", "arrow-right", _("Forward"), self.go_forward)
        add("up", "arrow-up", _("Up"), self.up)
        add("home", "home", _("Home"), lambda: self.open(self.home or "/"))
        add("refresh", "refresh", _("Refresh"), self.reload)
        tb.AddSeparator()
        add("mkdir", "folder-plus", _("New folder"), self.mkdir)
        add("newfile", "file-plus", _("New file"), self.new_file)
        add("upload", "upload", _("Upload"), self.upload)
        add("download", "download", _("Download"), self.download)
        tb.AddSeparator()
        add("copy", "copy", _("Copy"), lambda: self.to_clip(False))
        add("cut", "cut", _("Cut"), lambda: self.to_clip(True))
        add("paste", "clipboard", _("Paste"), self.paste)
        add("rename", "pencil", _("Rename"), self.rename)
        add("delete", "trash", _("Delete"), self.delete)
        tb.AddSeparator()
        add("list", "list-details", _("List view"), lambda: self.set_view("list"), wx.ITEM_RADIO)
        add("grid", "layout-grid", _("Grid view"), lambda: self.set_view("grid"), wx.ITEM_RADIO)
        add("hidden", "eye", _("Show hidden files"), self.toggle_hidden, wx.ITEM_CHECK)
        tb.AddStretchableSpace()
        self.filter = wx.SearchCtrl(tb, size=(220, -1))
        self.filter.ShowCancelButton(True)
        self.filter.SetDescriptiveText(_("Filter"))
        self.filter.Bind(wx.EVT_TEXT, lambda e: self._fill())
        tb.AddControl(self.filter)
        tb.Realize()
        self.tb = tb

        panel = wx.Panel(self)
        root = wx.BoxSizer(wx.VERTICAL)
        self.crumb = Breadcrumb(panel, self.open, self.contact.name)
        root.Add(self.crumb, 0, wx.EXPAND | wx.ALL, 4)
        split = wx.SplitterWindow(panel, style=wx.SP_LIVE_UPDATE | wx.SP_3DSASH)
        self.tree = wx.TreeCtrl(split, style=wx.TR_HIDE_ROOT | wx.TR_HAS_BUTTONS | wx.TR_SINGLE | wx.BORDER_NONE)
        self.tree_images = icons.ImageSet(16)
        self.tree.AssignImageList(self.tree_images.list)
        self.tree_root = self.tree.AddRoot("")
        self.tree.Bind(wx.EVT_TREE_ITEM_EXPANDING, self._expand)
        self.tree.Bind(wx.EVT_TREE_SEL_CHANGED, self._tree_sel)
        self.tree.Bind(wx.EVT_TREE_ITEM_RIGHT_CLICK, self._tree_menu)
        self.center = wx.Panel(split)
        cs = wx.BoxSizer(wx.VERTICAL)
        self.list = FileList(self.center, self)
        self.list_images = icons.ImageSet(18)
        self.list.AssignImageList(self.list_images.list, wx.IMAGE_LIST_SMALL)
        self.dim = wx.ItemAttr()
        self.dim.SetTextColour(wx.Colour("#8a8f98"))
        for i, (key, label, w) in enumerate(self.COLUMNS):
            self.list.InsertColumn(i, _(label), wx.LIST_FORMAT_RIGHT if key == "size" else wx.LIST_FORMAT_LEFT, w)
        self.list.Bind(wx.EVT_LIST_ITEM_ACTIVATED, lambda e: self.activate(self.rows[e.GetIndex()]))
        self.list.Bind(wx.EVT_LIST_ITEM_SELECTED, lambda e: self.update_status())
        self.list.Bind(wx.EVT_LIST_ITEM_DESELECTED, lambda e: self.update_status())
        self.list.Bind(wx.EVT_LIST_COL_CLICK, self._sort)
        self.list.Bind(wx.EVT_CONTEXT_MENU, self._list_menu)
        self.grid = FileGrid(self.center, self)
        cs.Add(self.list, 1, wx.EXPAND)
        cs.Add(self.grid, 1, wx.EXPAND)
        self.center.SetSizer(cs)
        split.SplitVertically(self.tree, self.center, 250)
        split.SetMinimumPaneSize(150)
        root.Add(split, 1, wx.EXPAND)
        panel.SetSizer(root)
        for w in (self.list, self.grid):
            w.SetDropTarget(_Drop(self))
        self.CreateStatusBar(2)
        self.SetStatusWidths([-1, 320])
        self.view = self.list
        self.set_view(self.app.store.settings().get("explorer_view", "list"))

    def _keys(self) -> None:
        entries = []
        for flags, key, fn in (
            (wx.ACCEL_ALT, wx.WXK_LEFT, self.go_back), (wx.ACCEL_ALT, wx.WXK_RIGHT, self.go_forward),
            (wx.ACCEL_ALT, wx.WXK_UP, self.up), (wx.ACCEL_ALT, wx.WXK_HOME, lambda: self.open(self.home or "/")),
            (wx.ACCEL_NORMAL, wx.WXK_F5, self.reload), (wx.ACCEL_CTRL, ord("1"), lambda: self.set_view("list")),
            (wx.ACCEL_CTRL, ord("2"), lambda: self.set_view("grid")),
            (wx.ACCEL_CTRL, ord("L"), self.crumb.start_edit), (wx.ACCEL_CTRL, ord("F"), self.filter.SetFocus),
            (wx.ACCEL_CTRL, ord("H"), self.toggle_hidden),
            (wx.ACCEL_CTRL | wx.ACCEL_SHIFT, ord("N"), self.mkdir), (wx.ACCEL_CTRL, ord("W"), self.Close),
        ):
            i = wx.NewIdRef()
            entries.append((flags, key, i))
            self.Bind(wx.EVT_MENU, lambda e, fn=fn: fn(), id=i)
        self.SetAcceleratorTable(wx.AcceleratorTable(entries))
        for w in (self.list, self.grid):
            w.Bind(wx.EVT_KEY_DOWN, self._key)

    def _key(self, e) -> None:
        k, ctrl = e.GetKeyCode(), e.ControlDown()
        fn = None
        if ctrl:
            fn = {ord("C"): lambda: self.to_clip(False), ord("X"): lambda: self.to_clip(True),
                  ord("V"): self.paste, ord("A"): self.select_all}.get(k)
        else:
            fn = {wx.WXK_DELETE: self.delete, wx.WXK_F2: self.rename, wx.WXK_BACK: self.up}.get(k)
        if fn:
            fn()
        else:
            e.Skip()

    # background work
    def _run(self, fn, done=None, label: str = "", retry=None) -> None:
        self.busy += 1
        self.SetStatusText(label or _("Working..."), 1)

        def ok(res):
            if not self:
                return
            self.busy -= 1
            self.SetStatusText("", 1)
            if done:
                done(res)

        def fail(exc):
            if not self:
                return
            self.busy -= 1
            self.SetStatusText(str(exc).splitlines()[-1] if str(exc) else "", 1)
            if isinstance(exc, HostKeyError) and not exc.changed and retry:
                self._trust(retry)
                return
            if isinstance(exc, SudoPasswordError) and retry:
                with wx.PasswordEntryDialog(self, str(exc), "vmcontacts") as d:
                    if d.ShowModal() == wx.ID_OK and d.GetValue():
                        self.sftp.sudo_password = d.GetValue()
                        retry()
                return
            error(self, exc)

        background(self.app, fn, ok, fail)

    def _trust(self, retry) -> None:
        def ask(key):
            msg = _("The authenticity of host {host} can't be established.\n\nKey fingerprint: {fp}\n\n"
                    "Trust this host and continue?").format(host=key["host"], fp=key["fingerprint"])
            if wx.MessageBox(msg, "vmcontacts", wx.YES_NO | wx.ICON_WARNING, self) != wx.YES:
                self.SetStatusText(_("Host key verification failed."), 1)
                return
            self._run(lambda: self.app.sessions.trust_host_key(self.contact, key), lambda r: retry())

        self._run(lambda: self.app.sessions.host_key(self.contact), ask)

    def _start(self) -> None:
        self._run(self.sftp.home, self._started, _("Connecting..."), retry=self._start)

    def _started(self, home: str) -> None:
        self.home = home
        self.tree.DeleteChildren(self.tree_root)
        self.nodes = {}
        h = self.tree.AppendItem(self.tree_root, _("Home"), self.tree_images.get("home"), data=home)
        self.nodes[home] = h
        self.tree.SetItemHasChildren(h, True)
        if home != "/":
            r = self.tree.AppendItem(self.tree_root, self.contact.name, self.tree_images.get("server"), data="/")
            self.nodes["/"] = r
            self.tree.SetItemHasChildren(r, True)
        self.open(home)

    # navigation
    def open(self, path: str, record: bool = True) -> None:
        path = posixpath.normpath(path or "/")
        if path.startswith("//"):
            path = "/" + path.lstrip("/")
        self.gen += 1
        gen = self.gen

        def done(entries):
            if gen != self.gen:
                return
            if record and self.path and path != self.path:
                self.back.append(self.path)
                self.fwd.clear()
            changed = path != self.path
            self.path, self.entries = path, entries
            if changed:
                self.filter.ChangeValue("")
                self._clear_sel()
            self.crumb.set_path(path)
            self._fill()
            self._sync_tree()

        self._run(lambda: self.sftp.listdir(path), done, _("Loading {path}").format(path=path),
                  retry=lambda: self.open(path, record))

    def reload(self) -> None:
        if self.path:
            self.open(self.path, False)
        else:
            self._start()

    def up(self) -> None:
        if self.path and self.path != "/":
            self.open(posixpath.dirname(self.path))

    def go_back(self) -> None:
        if self.back:
            self.fwd.append(self.path)
            self.open(self.back.pop(), False)

    def go_forward(self) -> None:
        if self.fwd:
            self.back.append(self.path)
            self.open(self.fwd.pop(), False)

    # tree
    def _node(self, parent, path: str):
        n = self.tree.AppendItem(parent, posixpath.basename(path), self.tree_images.get("folder-filled", FOLDER),
                                 data=path)
        self.tree.SetItemHasChildren(n, True)
        self.nodes.setdefault(path, n)
        return n

    def _populate(self, item, path: str, entries) -> None:
        if not item.IsOk():
            return
        dirs = [e.name for e in entries if e.is_dir and (self.hidden or not e.name.startswith("."))]
        existing = {}
        child, cookie = self.tree.GetFirstChild(item)
        while child.IsOk():
            existing[self.tree.GetItemText(child)] = child
            child, cookie = self.tree.GetNextChild(item, cookie)
        if list(existing) == dirs and self.tree.GetChildrenCount(item, False) == len(dirs):
            self.tree.SetItemHasChildren(item, bool(dirs))
            return
        self.tree.DeleteChildren(item)
        self.nodes = {}
        stack = [self.tree_root]
        while stack:
            parent = stack.pop()
            child, cookie = self.tree.GetFirstChild(parent)
            while child.IsOk():
                self.nodes.setdefault(self.tree.GetItemData(child), child)
                stack.append(child)
                child, cookie = self.tree.GetNextChild(parent, cookie)
        for d in dirs:
            self._node(item, posixpath.join(path, d))
        self.tree.SetItemHasChildren(item, bool(dirs))

    def _expand(self, e) -> None:
        item = e.GetItem()
        path = self.tree.GetItemData(item)
        if path and not self.tree.GetChildrenCount(item, False):
            def done(entries):
                if self and item.IsOk():
                    self._populate(item, path, entries)
                    if entries and self.tree.GetChildrenCount(item, False):
                        self.tree.Expand(item)
            background(self.app, lambda: self.sftp.listdir(path), done,
                       lambda exc: self and item.IsOk() and self.tree.SetItemHasChildren(item, False))

    def _sync_tree(self) -> None:
        n = self.nodes.get(self.path)
        if n is not None and n.IsOk():
            self._populate(n, self.path, self.entries)
            self._syncing = True
            self.tree.SelectItem(n)
            self.tree.EnsureVisible(n)
            self._syncing = False
        else:
            self.tree.UnselectAll()

    def _tree_sel(self, e) -> None:
        item = e.GetItem()
        if getattr(self, "_syncing", False) or not item.IsOk():
            return
        path = self.tree.GetItemData(item)
        if path and path != self.path:
            self.open(path)

    def _tree_menu(self, e) -> None:
        path = self.tree.GetItemData(e.GetItem())
        m = wx.Menu()
        icons.menu_item(self, m, _("Open"), lambda: self.open(path), "folder-open")
        icons.menu_item(self, m, _("Copy path"), lambda: copy_text(path), "link")
        self.tree.PopupMenu(m)
        m.Destroy()

    # listing
    def _fill(self) -> None:
        q = self.filter.GetValue().strip().lower()
        keep = [e.name for e in self.selected()]
        rows = [e for e in self.entries if (self.hidden or not e.name.startswith(".")) and q in e.name.lower()]
        keyf = {"name": lambda e: e.name.lower(), "size": lambda e: e.size, "type": lambda e: kind_of(e)[1],
                "mtime": lambda e: e.time, "mode": lambda e: e.mode, "owner": lambda e: e.owner}[self.sort_key]
        rows.sort(key=keyf, reverse=self.sort_desc)
        rows.sort(key=lambda e: not e.is_dir)
        self._clear_sel()
        self.rows = rows
        self.list.SetItemCount(len(rows))
        self.list.Refresh()
        self.grid.set_rows(rows)
        self._select(keep)
        self.update_status()

    def _text(self, i, col) -> str:
        if i >= len(self.rows):
            return ""
        e = self.rows[i]
        key = self.COLUMNS[col][0]
        if key == "name":
            return e.name
        if key == "size":
            return "" if e.is_dir else human_bytes(e.size)
        if key == "type":
            return kind_of(e)[1]
        if key == "mtime":
            return fmt_mtime(e)
        return getattr(e, key)

    def _image(self, i) -> int:
        if i >= len(self.rows):
            return -1
        icon, _l, color = kind_of(self.rows[i])
        return self.list_images.get(icon, color)

    def _attr(self, i):
        if i < len(self.rows) and self.rows[i].name.startswith("."):
            return self.dim
        return None

    def _sort(self, e) -> None:
        key = self.COLUMNS[e.GetColumn()][0]
        self.sort_desc = not self.sort_desc if key == self.sort_key else False
        self.sort_key = key
        self._fill()

    def set_view(self, mode: str) -> None:
        keep = [e.name for e in self.selected()]
        self.view = self.grid if mode == "grid" else self.list
        self.list.Show(self.view is self.list)
        self.grid.Show(self.view is self.grid)
        self.tb.ToggleTool(self.tools["grid" if mode == "grid" else "list"], True)
        self.center.Layout()
        self._select(keep)
        if self.app.store.settings().get("explorer_view", "list") != mode:
            self.app.store.set_settings({"explorer_view": mode})

    def toggle_hidden(self) -> None:
        self.hidden = not self.hidden
        self.tb.ToggleTool(self.tools["hidden"], self.hidden)
        self._fill()
        self._sync_tree()

    def selected(self) -> list:
        if self.view is self.grid:
            return self.grid.selection()
        out, i = [], self.list.GetFirstSelected()
        while i != -1:
            if i < len(self.rows):
                out.append(self.rows[i])
            i = self.list.GetNextSelected(i)
        return out

    def _clear_sel(self) -> None:
        i = self.list.GetFirstSelected()
        while i != -1:
            self.list.Select(i, False)
            i = self.list.GetNextSelected(i)
        self.grid.sel.clear()

    def _select(self, names) -> None:
        names = set(names)
        self.grid.select(names)
        for i, e in enumerate(self.rows):
            if e.name in names:
                self.list.Select(i)

    def select_all(self) -> None:
        self._select(e.name for e in self.rows)
        self.update_status()

    def update_status(self) -> None:
        sel = self.selected()
        if sel:
            size = sum(e.size for e in sel if not e.is_dir)
            text = _("{n} of {total} selected").format(n=len(sel), total=len(self.rows))
            if size:
                text += f"  ·  {human_bytes(size)}"
        else:
            text = _("{n} items").format(n=len(self.rows))
        self.SetStatusText(text, 0)
        t = self.tb
        t.EnableTool(self.tools["back"], bool(self.back))
        t.EnableTool(self.tools["fwd"], bool(self.fwd))
        t.EnableTool(self.tools["up"], bool(self.path) and self.path != "/")
        for k in ("download", "copy", "cut", "delete"):
            t.EnableTool(self.tools[k], bool(sel))
        t.EnableTool(self.tools["rename"], len(sel) == 1)
        t.EnableTool(self.tools["paste"], bool(self.clip))

    def _list_menu(self, e) -> None:
        pos = self.list.ScreenToClient(e.GetPosition())
        i, _f = self.list.HitTest(pos)
        if i == -1 and e.GetPosition() != wx.DefaultPosition:
            self._clear_sel()
            self.update_status()
        self.context(self.list)

    def context(self, win) -> None:
        sel = self.selected()
        m = wx.Menu()
        add = lambda label, fn, icon, accel="": icons.menu_item(self, m, label, fn, icon, accel)  # noqa: E731
        if len(sel) == 1:
            e = sel[0]
            add(_("Open"), lambda: self.activate(e), "folder-open" if e.is_dir else "external-link")
            if not e.is_dir:
                add(_("Edit as text"), lambda: self.edit_text(e), "file-text")
                add(_("View as hex"), lambda: self.view_hex(e), "file-code")
            m.AppendSeparator()
        if sel:
            add(_("Download"), self.download, "download")
            add(_("Copy"), lambda: self.to_clip(False), "copy", "Ctrl+C")
            add(_("Cut"), lambda: self.to_clip(True), "cut", "Ctrl+X")
        if self.clip:
            add(_("Paste"), self.paste, "clipboard", "Ctrl+V")
        if sel:
            if len(sel) == 1:
                add(_("Rename"), self.rename, "pencil", "F2")
            add(_("Delete"), self.delete, "trash", "Del")
            m.AppendSeparator()
            if len(sel) == 1:
                path = self._full(sel[0])
                add(_("Copy path"), lambda: copy_text(path), "link")
                add(_("Properties"), lambda: self.properties(sel[0]), "info-circle")
        else:
            add(_("New folder"), self.mkdir, "folder-plus")
            add(_("New file"), self.new_file, "file-plus")
            add(_("Upload"), self.upload, "upload")
            add(_("Upload folder"), self.upload_dir, "upload")
            m.AppendSeparator()
            add(_("Refresh"), self.reload, "refresh", "F5")
        win.PopupMenu(m)
        m.Destroy()

    def _full(self, e) -> str:
        return posixpath.join(self.path, e.name)

    # actions
    def activate(self, e) -> None:
        path = self._full(e)
        if e.is_dir:
            self.open(path)
        elif e.link:
            self._run(lambda: self.sftp.is_dir(path), lambda d: self.open(path) if d else self.open_local(e))
        else:
            self.open_local(e)

    def _fetch(self, e, done, limit: int = 0) -> None:
        if limit and e.size > limit:
            error(self, _("The file is too large to open here."))
            return
        remote = self._full(e)
        d = tempfile.mkdtemp(dir=self.tmp)
        local = os.path.join(d, e.name)
        self._run(lambda: self.sftp.get(remote, local), lambda r: done(remote, local),
                  _("Downloading {name}").format(name=e.name))

    def open_local(self, e) -> None:
        self._fetch(e, lambda remote, local: wx.LaunchDefaultApplication(local))

    def edit_text(self, e) -> None:
        def show(remote, local):
            with open(local, "rb") as f:
                data = f.read()
            try:
                text = data.decode("utf-8")
            except UnicodeDecodeError:
                error(self, _("This is not a UTF-8 text file."))
                return
            with TextDialog(self, e.name, text) as d:
                if d.ShowModal() != wx.ID_OK:
                    return
                new = d.text.GetValue()
            if new == text:
                return
            with open(local, "wb") as f:
                f.write(new.encode())
            self._run(lambda: self.sftp.put(local, remote), lambda r: self.reload(), _("Saving..."))

        self._fetch(e, show, 2 << 20)

    def view_hex(self, e) -> None:
        def show(remote, local):
            with open(local, "rb") as f:
                data = f.read(64 << 10)
            with TextDialog(self, e.name, hexdump(data), True) as d:
                d.ShowModal()

        self._fetch(e, show, 64 << 20)

    def properties(self, e) -> None:
        with PropertiesDialog(self, self._full(e), e) as d:
            d.ShowModal()

    def download(self) -> None:
        sel = self.selected()
        if not sel:
            return
        start = os.path.expanduser("~/Downloads")
        with wx.DirDialog(self, _("Download to"), defaultPath=start if os.path.isdir(start) else "") as d:
            if d.ShowModal() != wx.ID_OK:
                return
            dest = d.GetPath()
        clash = [e.name for e in sel if os.path.exists(os.path.join(dest, e.name))]
        if clash and not confirm(self, _("Overwrite {n} existing items?").format(n=len(clash))):
            return
        base = self.path

        def work():
            for e in sel:
                self.sftp.get(posixpath.join(base, e.name), os.path.join(dest, e.name), e.is_dir)

        self._run(work, lambda r: self.SetStatusText(_("Download finished."), 1), _("Downloading..."))

    def upload(self) -> None:
        with wx.FileDialog(self, _("Upload"), style=wx.FD_OPEN | wx.FD_MULTIPLE | wx.FD_FILE_MUST_EXIST) as d:
            if d.ShowModal() == wx.ID_OK:
                self.upload_files(d.GetPaths())

    def upload_dir(self) -> None:
        with wx.DirDialog(self, _("Upload folder")) as d:
            if d.ShowModal() == wx.ID_OK:
                self.upload_files([d.GetPath()])

    def upload_files(self, files) -> None:
        if not self.path or not files:
            return
        have = {e.name for e in self.entries}
        clash = [f for f in files if os.path.basename(f.rstrip("/\\")) in have]
        if clash and not confirm(self, _("Overwrite {n} existing items?").format(n=len(clash))):
            return
        base = self.path

        def work():
            for f in files:
                f = f.rstrip("/\\")
                self.sftp.put(f, posixpath.join(base, os.path.basename(f)), os.path.isdir(f))

        self._run(work, lambda r: self.reload(), _("Uploading..."))

    def _ask_name(self, title: str, value: str = ""):
        name = wx.GetTextFromUser(_("Name"), title, value, self).strip()
        if not name:
            return None
        if "/" in name or name in (".", ".."):
            error(self, _("Invalid name: {name}").format(name=name))
            return None
        return name

    def mkdir(self) -> None:
        name = self._ask_name(_("New folder")) if self.path else None
        if name:
            target = posixpath.join(self.path, name)
            self._run(lambda: self.sftp.mkdir(target), lambda r: self.reload())

    def new_file(self) -> None:
        name = self._ask_name(_("New file")) if self.path else None
        if not name:
            return
        if any(e.name == name for e in self.entries):
            error(self, _("{name} already exists.").format(name=name))
            return
        local = os.path.join(tempfile.mkdtemp(dir=self.tmp), "empty")
        open(local, "wb").close()
        target = posixpath.join(self.path, name)
        self._run(lambda: self.sftp.put(local, target), lambda r: self.reload())

    def rename(self) -> None:
        sel = self.selected()
        if len(sel) != 1:
            return
        name = self._ask_name(_("Rename"), sel[0].name)
        if name and name != sel[0].name:
            src, dst = self._full(sel[0]), posixpath.join(self.path, name)
            self._run(lambda: self.sftp.rename(src, dst), lambda r: self.reload())

    def delete(self) -> None:
        sel = self.selected()
        if not sel or not confirm(self, _("Delete {n} items on the remote host?").format(n=len(sel))):
            return
        base = self.path

        def work():
            for e in sel:
                self.sftp.remove(posixpath.join(base, e.name), e.is_dir)

        self._run(work, lambda r: self.reload(), _("Deleting..."))

    def to_clip(self, cut: bool) -> None:
        sel = self.selected()
        if sel:
            self.clip = [(self._full(e), e.is_dir) for e in sel]
            self.cut = cut
            self.update_status()

    def paste(self) -> None:
        if not self.clip or not self.path:
            return
        items, cut, base = list(self.clip), self.cut, self.path
        have = {e.name for e in self.entries}
        plan = []
        for src, is_dir in items:
            name = posixpath.basename(src)
            if is_dir and (base == src or base.startswith(src + "/")):
                error(self, _("Cannot paste a folder into itself."))
                return
            if cut and posixpath.dirname(src) == base:
                continue
            if name in have:
                if cut:
                    error(self, _("{name} already exists.").format(name=name))
                    return
                stem, ext = (name, "") if is_dir else posixpath.splitext(name)
                n = 1
                while True:
                    cand = f"{stem} copy{'' if n == 1 else ' ' + str(n)}{ext}"
                    if cand not in have:
                        name = cand
                        break
                    n += 1
            have.add(name)
            plan.append((src, posixpath.join(base, name), is_dir))
        if not plan:
            return

        def work():
            for src, dst, is_dir in plan:
                if cut:
                    self.sftp.rename(src, dst)
                else:
                    self.sftp.copy(src, dst, is_dir)

        def done(_r):
            if cut:
                self.clip = []
            self.reload()

        self._run(work, done, _("Moving...") if cut else _("Copying..."))

    def _close(self, e) -> None:
        self.app.worker.run(self.sftp.close)
        shutil.rmtree(self.tmp, ignore_errors=True)
        self.Destroy()
