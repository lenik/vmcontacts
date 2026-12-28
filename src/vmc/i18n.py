# Copyright (C) 2026 Lenik <vmcontacts@bodz.net>
# SPDX-License-Identifier: AGPL-3.0-or-later

from __future__ import annotations

import gettext
import locale
import os
from pathlib import Path

TEXT_DOMAIN = "vmcontacts"

_trans: gettext.NullTranslations = gettext.NullTranslations()


def _(msg: str) -> str:
    return _trans.gettext(msg)


def N_(msg: str) -> str:
    return msg


def _languages():
    """Windows and macOS GUI sessions usually leave LANG unset."""
    import sys

    if any(os.environ.get(k) for k in ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG")):
        return None
    lang = ""
    if os.name == "nt":
        import ctypes

        try:
            lang = locale.windows_locale.get(ctypes.windll.kernel32.GetUserDefaultUILanguage(), "")
        except (AttributeError, OSError):
            lang = ""
    elif sys.platform == "darwin":
        import subprocess

        try:
            out = subprocess.run(["defaults", "read", "-g", "AppleLanguages"], capture_output=True,
                                 timeout=2).stdout.decode(errors="replace")
        except (OSError, subprocess.TimeoutExpired):
            out = ""
        for line in out.splitlines():
            item = line.strip().strip('",')
            if item and item not in "()":
                parts = item.split("-")
                lang = parts[0] + ("_" + parts[-1] if len(parts) > 1 and len(parts[-1]) == 2 else "")
                if parts[0] == "zh" and len(lang) == 2:
                    lang = "zh_TW" if "Hant" in parts else "zh_CN"
                break
    return [lang] if lang else None


def init_i18n(argv0: str) -> gettext.NullTranslations:
    global _trans
    try:
        locale.setlocale(locale.LC_ALL, "")
    except locale.Error:
        pass
    localedir = os.environ.get("VMCONTACTS_LOCALEDIR")
    if not localedir:
        from .plat import bundle_dir

        exe = Path(argv0).resolve()
        build_po = exe.parent / "po"
        bundled = bundle_dir() / "locale"
        if bundled.is_dir():
            localedir = str(bundled)
        elif build_po.is_dir():
            localedir = str(build_po)
        else:
            inst = exe.parent.parent / "share" / "locale"
            if inst.is_dir():
                localedir = str(inst)
    _trans = gettext.translation(TEXT_DOMAIN, localedir=localedir, languages=_languages(), fallback=True)
    return _trans
