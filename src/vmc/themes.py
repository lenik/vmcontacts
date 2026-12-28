# Copyright (C) 2026 Lenik <vmcontacts@bodz.net>
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Discovery of installed vibe-themes GTK themes."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

GROUPS = ("Persona", "Vibe", "Festival", "Country")

_MEMBERS = {
    "Persona": "innocent maiden lgbtq lesbian lady gal tomboy gym-bro femboy moe-girl tycoon rugged agent heir lolita",
    "Vibe": "ms-dos matrix-ii resident-evil windows-95 osx x-files only-yesterday yesterday morandi aroma ballet "
            "perfume makeup grape tomato mangosteen knit liaozhai thrones",
    "Festival": "january february march april may june july august september october november december",
}
_GROUP_OF = {name: g for g, names in _MEMBERS.items() for name in names.split()}
_COLOR = re.compile(r"@define-color\s+([\w-]+)\s+(#[0-9A-Fa-f]{3,8})\s*;")


@dataclass
class Theme:
    id: str
    name: str
    group: str
    path: Path
    colors: dict = field(default_factory=dict)

    @property
    def dark(self) -> bool:
        return luminance(self.colors.get("theme_bg_color", "#ffffff")) < 0.5

    def color(self, key: str, default: str) -> str:
        return self.colors.get(key, default)


def luminance(hexcolor: str) -> float:
    h = hexcolor.lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    r, g, b = (int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def theme_dirs() -> list:
    env = os.environ.get("VMCONTACTS_THEMES")
    if env:
        return [Path(p) for p in env.split(os.pathsep) if p]
    from .plat import MACOS, WINDOWS, bundle_dir, data_home

    home = data_home()
    dirs = [home / "themes", Path(os.path.expanduser("~/.themes")), home / "vmcontacts" / "themes",
            bundle_dir() / "themes"]
    if WINDOWS or MACOS:
        return dirs
    for d in (os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share").split(":"):
        if d:
            dirs.append(Path(d) / "themes")
    return dirs


def _group(tid: str, root: Path) -> str:
    scheme = root.parent / "color-schemes" / f"{tid}.colors"
    try:
        m = re.search(r"^Group=(\w+)", scheme.read_text(encoding="utf-8", errors="replace"), re.M)
        if m:
            return m.group(1)
    except OSError:
        pass
    base = re.sub(r"^(dark|light)-", "", tid)
    if base.startswith("country-"):
        return "Country"
    return _GROUP_OF.get(base, "Vibe")


def load(directory: Path) -> Optional[Theme]:
    css = directory / "gtk-3.0" / "gtk.css"
    index = directory / "index.theme"
    try:
        meta = index.read_text(encoding="utf-8", errors="replace")
        if "Vibe Themes" not in meta:
            return None
        text = css.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    m = re.search(r"^Name=(.+)$", meta, re.M)
    colors = dict(_COLOR.findall(text))
    if "theme_bg_color" not in colors:
        return None
    return Theme(directory.name, m.group(1).strip() if m else directory.name,
                 _group(directory.name, directory.parent), css, colors)


def discover() -> list:
    found: dict = {}
    for root in theme_dirs():
        if not root.is_dir():
            continue
        for d in root.iterdir():
            if d.name not in found and d.is_dir():
                t = load(d)
                if t:
                    found[d.name] = t
    order = {g: i for i, g in enumerate(GROUPS)}
    return sorted(found.values(), key=lambda t: (order.get(t.group, 99), t.name.lower(), t.dark))


def find(tid: str) -> Optional[Theme]:
    if not tid or "/" in tid or tid.startswith("."):
        return None
    for root in theme_dirs():
        t = load(root / tid)
        if t:
            return t
    return None
