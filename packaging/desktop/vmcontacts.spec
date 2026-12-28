# SPDX-License-Identifier: AGPL-3.0-or-later
# PyInstaller recipe for the Windows and macOS desktop builds.
import os
import subprocess
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules, copy_metadata

root = Path(SPECPATH).resolve().parents[1]
work = Path(workpath)
work.mkdir(parents=True, exist_ok=True)
version = os.environ.get("VMCONTACTS_VERSION") or (root / "VERSION").read_text().strip().lstrip("v")

entry = work / "vmcontacts_main.py"
entry.write_text((root / "src" / "vmcontacts.py").read_text(encoding="utf-8").replace("@VERSION@", version),
                 encoding="utf-8")

datas = [(str(root / "data" / "icons"), "icons")]
for lang in (root / "po" / "LINGUAS").read_text().split():
    mo = work / "locale" / lang / "LC_MESSAGES" / "vmcontacts.mo"
    mo.parent.mkdir(parents=True, exist_ok=True)
    try:
        subprocess.run(["msgfmt", "-o", str(mo), str(root / "po" / f"{lang}.po")], check=True)
    except (OSError, subprocess.CalledProcessError):
        prebuilt = root / "build" / "po" / lang / "LC_MESSAGES" / "vmcontacts.mo"
        if not prebuilt.exists():
            continue
        mo.write_bytes(prebuilt.read_bytes())
    datas.append((str(mo), f"locale/{lang}/LC_MESSAGES"))
datas += copy_metadata("keyring")

sys.path.insert(0, str(root / "src"))
hidden = collect_submodules("vmc") + collect_submodules("keyring.backends") + ["wx.adv", "wx.dataview", "wx.grid"]

a = Analysis([str(entry)], pathex=[str(root / "src")], datas=datas, hiddenimports=hidden,
             excludes=["tkinter", "numpy", "pytest"])
pyz = PYZ(a.pure)
here = Path(SPECPATH)
icon = str(here / "vmcontacts.ico") if sys.platform == "win32" else os.environ.get("VMCONTACTS_ICNS")

gui = EXE(pyz, a.scripts, [], exclude_binaries=True, name="vmcontacts", console=False, icon=icon, upx=False)
parts = [gui]
if sys.platform == "win32":
    parts.append(EXE(pyz, a.scripts, [], exclude_binaries=True, name="vmcontacts-cli", console=True, icon=icon,
                     upx=False))
coll = COLLECT(*parts, a.binaries, a.datas, name="vmcontacts", upx=False)
if sys.platform == "darwin":
    app = BUNDLE(coll, name="vmcontacts.app", icon=icon, bundle_identifier="net.bodz.vmcontacts",
                 version=version,
                 info_plist={"NSHighResolutionCapable": True, "CFBundleShortVersionString": version,
                             "LSMinimumSystemVersion": "11.0",
                             "NSAppleEventsUsageDescription": "vmcontacts opens SSH sessions in Terminal."})
