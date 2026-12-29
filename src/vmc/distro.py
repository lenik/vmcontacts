# Copyright (C) 2026 Lenik <vmcontacts@bodz.net>
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Identify an OS family or Linux/BSD distribution from image names and labels."""

from __future__ import annotations

# id, label, family, color, aliases (matched as substrings, longest first)
_RAW = (
    ("windows", "Windows", "windows", "#0078d4", ("windows", "win32", "win64", "win server")),
    ("macos", "macOS", "macos", "#555555", ("macos", "mac os", "darwin", "osx")),
    ("debian", "Debian", "linux", "#a80030", ("debian", "debuerreotype", "bookworm", "bullseye", "buster", "trixie", "stretch", "jessie")),
    ("ubuntu", "Ubuntu", "linux", "#e95420", ("ubuntu",)),
    ("kubuntu", "Kubuntu", "linux", "#0079c1", ("kubuntu",)),
    ("xubuntu", "Xubuntu", "linux", "#333333", ("xubuntu",)),
    ("lubuntu", "Lubuntu", "linux", "#0068c8", ("lubuntu",)),
    ("ubuntu-mate", "Ubuntu MATE", "linux", "#84a454", ("ubuntu mate", "ubuntu-mate")),
    ("ubuntu-budgie", "Ubuntu Budgie", "linux", "#4c4c4c", ("ubuntu budgie", "ubuntu-budgie")),
    ("pop", "Pop!_OS", "linux", "#48b9c7", ("pop!_os", "pop os", "pop-os", "pop_os")),
    ("elementary", "elementary OS", "linux", "#64baff", ("elementary",)),
    ("zorin", "Zorin OS", "linux", "#15a6f0", ("zorin",)),
    ("mint", "Linux Mint", "linux", "#87cf3e", ("linux mint", "linuxmint", "mint")),
    ("lmde", "LMDE", "linux", "#87cf3e", ("lmde",)),
    ("neon", "KDE neon", "linux", "#1d99f3", ("kde neon", " neon")),
    ("tuxedo", "TUXEDO OS", "linux", "#000000", ("tuxedo",)),
    ("kali", "Kali Linux", "linux", "#5577aa", ("kali",)),
    ("parrot", "Parrot OS", "linux", "#15e0ed", ("parrot",)),
    ("tails", "Tails", "linux", "#56347c", ("tails",)),
    ("whonix", "Whonix", "linux", "#56347c", ("whonix",)),
    ("pureos", "PureOS", "linux", "#5a2d81", ("pureos", "pure os")),
    ("devuan", "Devuan", "linux", "#003399", ("devuan",)),
    ("mx", "MX Linux", "linux", "#000000", ("mx linux", "mxlinux", " mx-")),
    ("antiX", "antiX", "linux", "#980000", ("antix",)),
    ("sparky", "SparkyLinux", "linux", "#ee1c25", ("sparky",)),
    ("deepin", "deepin", "linux", "#007cff", ("deepin",)),
    ("uos", "UnionTech OS", "linux", "#d71418", ("uniontech", "uos ", "uos-")),
    ("kylin", "Kylin", "linux", "#e60012", ("kylin",)),
    ("neokylin", "NeoKylin", "linux", "#e60012", ("neokylin", "neo kylin")),
    ("openeuler", "openEuler", "linux", "#c7000b", ("openeuler", "open euler")),
    ("euleros", "EulerOS", "linux", "#c7000b", ("euleros", "euler os")),
    ("anolis", "Anolis OS", "linux", "#ff6a00", ("anolis",)),
    ("alinux", "Alibaba Cloud Linux", "linux", "#ff6a00", ("alinux", "alibaba cloud linux", "aliyun linux")),
    ("tencentos", "TencentOS", "linux", "#0052d9", ("tencentos", "tencent os", "tlinux")),
    ("opencloudos", "OpenCloudOS", "linux", "#0052d9", ("opencloudos",)),
    ("hikos", "HikOS", "linux", "#c8102e", ("hikos", "hik os")),
    ("bclinux", "BC-Linux", "linux", "#c7000b", ("bclinux", "bc-linux")),
    ("fusionos", "FusionOS", "linux", "#c7000b", ("fusionos",)),
    ("redhat", "Red Hat", "linux", "#ee0000", ("red hat", "redhat", "rhel")),
    ("fedora", "Fedora", "linux", "#51a2da", ("fedora",)),
    ("centos", "CentOS", "linux", "#932279", ("centos",)),
    ("centos-stream", "CentOS Stream", "linux", "#932279", ("centos stream", "centos-stream")),
    ("rocky", "Rocky Linux", "linux", "#10b981", ("rocky",)),
    ("alma", "AlmaLinux", "linux", "#0000ff", ("almalinux", "alma linux", "alma")),
    ("oracle", "Oracle Linux", "linux", "#c74634", ("oracle linux", "oraclelinux", " ol ")),
    ("scientific", "Scientific Linux", "linux", "#7f2b82", ("scientific linux", "scientificlinux")),
    ("springdale", "Springdale Linux", "linux", "#8b0000", ("springdale",)),
    ("circle", "Circle Linux", "linux", "#1f6feb", ("circle linux", "circlelinux")),
    ("amazon", "Amazon Linux", "linux", "#ff9900", ("amazon linux", "amzn", "amazonlinux")),
    ("clearlinux", "Clear Linux", "linux", "#00aeef", ("clear linux", "clearlinux")),
    ("photon", "Photon OS", "linux", "#003d79", ("photon",)),
    ("mariner", "CBL-Mariner", "linux", "#0078d4", ("cbl-mariner", "mariner", "azure linux")),
    ("azurelinux", "Azure Linux", "linux", "#0078d4", ("azurelinux",)),
    ("suse", "SUSE", "linux", "#0c322c", ("suse linux", " suse")),
    ("opensuse", "openSUSE", "linux", "#73ba25", ("opensuse", "open suse")),
    ("opensuse-leap", "openSUSE Leap", "linux", "#73ba25", ("opensuse leap", "leap")),
    ("opensuse-tumbleweed", "openSUSE Tumbleweed", "linux", "#73ba25", ("tumbleweed",)),
    ("sles", "SLES", "linux", "#0c322c", ("sles", "suse linux enterprise")),
    ("sled", "SLED", "linux", "#0c322c", ("sled", "suse linux enterprise desktop")),
    ("microos", "openSUSE MicroOS", "linux", "#73ba25", ("microos",)),
    ("alpine", "Alpine Linux", "linux", "#0d597f", ("alpine",)),
    ("wolfi", "Wolfi", "linux", "#0d597f", ("wolfi",)),
    ("chainguard", "Chainguard", "linux", "#6e56cf", ("chainguard",)),
    ("arch", "Arch Linux", "linux", "#1793d1", ("arch linux", "archlinux", " arch")),
    ("manjaro", "Manjaro", "linux", "#35bf5c", ("manjaro",)),
    ("endeavouros", "EndeavourOS", "linux", "#7f3fbf", ("endeavour",)),
    ("garuda", "Garuda Linux", "linux", "#e91e63", ("garuda",)),
    ("artix", "Artix Linux", "linux", "#41b4e0", ("artix",)),
    ("arco", "ArcoLinux", "linux", "#3584e4", ("arco linux", "arcolinux")),
    ("cachyos", "CachyOS", "linux", "#00d4aa", ("cachyos", "cachy os")),
    ("gentoo", "Gentoo", "linux", "#54487a", ("gentoo",)),
    ("funtoo", "Funtoo", "linux", "#6a4c93", ("funtoo",)),
    ("calculate", "Calculate Linux", "linux", "#88b04b", ("calculate linux",)),
    ("slackware", "Slackware", "linux", "#000000", ("slackware",)),
    ("salix", "Salix", "linux", "#3d6b35", ("salix",)),
    ("slackel", "Slackel", "linux", "#2e3436", ("slackel",)),
    ("void", "Void Linux", "linux", "#478061", ("void linux", "voidlinux", " void")),
    ("nixos", "NixOS", "linux", "#5277c3", ("nixos", "nix os")),
    ("guix", "Guix System", "linux", "#ffcc00", ("guix",)),
    ("solus", "Solus", "linux", "#5294e2", ("solus",)),
    ("mageia", "Mageia", "linux", "#2397d4", ("mageia",)),
    ("openmandriva", "OpenMandriva", "linux", "#3aaa35", ("openmandriva", "mandriva")),
    ("rosa", "ROSA", "linux", "#e31e24", ("rosa linux", "rosa")),
    ("pclinuxos", "PCLinuxOS", "linux", "#0f4c81", ("pclinuxos",)),
    ("alt", "ALT Linux", "linux", "#d22630", ("alt linux", "altlinux")),
    ("astra", "Astra Linux", "linux", "#d22630", ("astra linux", "astralinux")),
    ("redos", "RED OS", "linux", "#d22630", ("red os", "redos")),
    ("rosa-fresh", "ROSA Fresh", "linux", "#e31e24", ("rosa fresh",)),
    ("clearos", "ClearOS", "linux", "#00aeef", ("clearos",)),
    ("navylinux", "Navy Linux", "linux", "#003366", ("navy linux",)),
    ("kaos", "KaOS", "linux", "#1d99f3", ("kaos",)),
    ("nitrux", "Nitrux", "linux", "#1a73e8", ("nitrux",)),
    ("blendos", "blendOS", "linux", "#7c3aed", ("blendos",)),
    ("vanilla", "Vanilla OS", "linux", "#f5c518", ("vanilla os", "vanillaos")),
    ("silverblue", "Fedora Silverblue", "linux", "#51a2da", ("silverblue",)),
    ("kinoite", "Fedora Kinoite", "linux", "#51a2da", ("kinoite",)),
    ("coreos", "Fedora CoreOS", "linux", "#51a2da", ("coreos", "core os", "fcos")),
    ("flatcar", "Flatcar", "linux", "#7ad3f0", ("flatcar",)),
    ("rancheros", "RancherOS", "linux", "#0075a8", ("rancheros", "rancher os")),
    ("bottlerocket", "Bottlerocket", "linux", "#ff9900", ("bottlerocket",)),
    ("talos", "Talos Linux", "linux", "#ff7300", ("talos",)),
    ("kairos", "Kairos", "linux", "#00b4d8", ("kairos",)),
    ("vyos", "VyOS", "linux", "#5b2c6f", ("vyos",)),
    ("openwrt", "OpenWrt", "linux", "#00b5e2", ("openwrt", "lede")),
    ("immortalwrt", "ImmortalWrt", "linux", "#00b5e2", ("immortalwrt",)),
    ("libreelec", "LibreELEC", "linux", "#e31c23", ("libreelec",)),
    ("coreelec", "CoreELEC", "linux", "#e31c23", ("coreelec",)),
    ("osmc", "OSMC", "linux", "#1a73e8", ("osmc",)),
    ("raspbian", "Raspberry Pi OS", "linux", "#c51a4a", ("raspbian", "raspberry pi", "raspberrypi", "raspios")),
    ("dietpi", "DietPi", "linux", "#2c3e50", ("dietpi",)),
    ("armbian", "Armbian", "linux", "#e95420", ("armbian",)),
    ("volumio", "Volumio", "linux", "#66cc66", ("volumio",)),
    ("proxmox", "Proxmox VE", "linux", "#e57000", ("proxmox",)),
    ("truenas", "TrueNAS", "linux", "#0095d5", ("truenas", "freenas")),
    ("xcpng", "XCP-ng", "linux", "#1a1a1a", ("xcp-ng", "xcpng")),
    ("openmediavault", "OpenMediaVault", "linux", "#5aa845", ("openmediavault", "omv")),
    ("unraid", "Unraid", "linux", "#f15a2c", ("unraid",)),
    ("synology", "DSM", "linux", "#b5b5b6", ("synology", "dsm")),
    ("qnap", "QTS", "linux", "#0c4da2", ("qnap", "qts")),
    ("chromeos", "ChromeOS", "linux", "#4285f4", ("chromeos", "chrome os", "chromium os")),
    ("brunch", "Brunch", "linux", "#4285f4", ("brunch",)),
    ("steamos", "SteamOS", "linux", "#1a9fff", ("steamos", "steam os")),
    ("chimeraos", "ChimeraOS", "linux", "#7c3aed", ("chimeraos", "chimera os")),
    ("batocera", "Batocera", "linux", "#e31c23", ("batocera",)),
    ("recalbox", "Recalbox", "linux", "#e31c23", ("recalbox",)),
    ("lakka", "Lakka", "linux", "#f5c518", ("lakka",)),
    ("tinycore", "Tiny Core", "linux", "#4a90d9", ("tiny core", "tinycore")),
    ("slitaz", "SliTaz", "linux", "#d22630", ("slitaz",)),
    ("puppy", "Puppy Linux", "linux", "#f4a261", ("puppy linux", "puppylinux")),
    ("absolute", "Absolute Linux", "linux", "#2e8b57", ("absolute linux",)),
    ("bodhi", "Bodhi Linux", "linux", "#6aaa3a", ("bodhi",)),
    ("peppermint", "Peppermint OS", "linux", "#e31c23", ("peppermint",)),
    ("linuxlite", "Linux Lite", "linux", "#f5c518", ("linux lite", "linuxlite")),
    ("q4os", "Q4OS", "linux", "#2e86ab", ("q4os",)),
    ("mx-fluxbox", "MX Fluxbox", "linux", "#000000", ("mx fluxbox",)),
    ("siduction", "Siduction", "linux", "#a80030", ("siduction",)),
    ("spiral", "SpiralLinux", "linux", "#a80030", ("spiral linux", "spirallinux")),
    ("nitruxos", "Nitrux", "linux", "#1a73e8", ("nitruxos",)),
    ("endless", "Endless OS", "linux", "#e31c23", ("endless os", "endlessos")),
    ("zorinos", "Zorin OS", "linux", "#15a6f0", ("zorinos",)),
    ("kdeneon", "KDE neon", "linux", "#1d99f3", ("kdeneon",)),
    ("trisquel", "Trisquel", "linux", "#0b5fff", ("trisquel",)),
    ("parabola", "Parabola", "linux", "#a05eb5", ("parabola",)),
    ("hyperbola", "Hyperbola", "linux", "#5c4d7a", ("hyperbola",)),
    ("dragora", "Dragora", "linux", "#333333", ("dragora",)),
    ("guixsd", "Guix", "linux", "#ffcc00", ("guixsd",)),
    ("kiss", "KISS Linux", "linux", "#111111", ("kiss linux",)),
    ("crux", "CRUX", "linux", "#333399", ("crux",)),
    ("lunar", "Lunar Linux", "linux", "#c0c0c0", ("lunar linux",)),
    ("sourcemage", "Source Mage", "linux", "#4169e1", ("source mage", "sourcemage")),
    ("gobolinux", "GoboLinux", "linux", "#2e8b57", ("gobolinux",)),
    ("lfs", "Linux From Scratch", "linux", "#333333", ("linux from scratch",)),
    ("clear", "Clear Linux", "linux", "#00aeef", (" intel clear",)),
    ("wrt", "OpenWrt", "linux", "#00b5e2", (" wrt",)),
    ("android", "Android", "linux", "#3ddc84", ("android",)),
    ("lineage", "LineageOS", "linux", "#167c80", ("lineageos", "lineage os")),
    ("graphene", "GrapheneOS", "linux", "#000000", ("grapheneos", "graphene os")),
    ("postmarket", "postmarketOS", "linux", "#009900", ("postmarketos", "postmarket")),
    ("ubuntu-touch", "Ubuntu Touch", "linux", "#e95420", ("ubuntu touch", "ubports")),
    ("sailfish", "Sailfish OS", "linux", "#053a4e", ("sailfish",)),
    ("tizen", "Tizen", "linux", "#00b4e6", ("tizen",)),
    ("webos", "webOS", "linux", "#a50034", ("webos", "web os")),
    ("freebsd", "FreeBSD", "bsd", "#ab2b28", ("freebsd", "free bsd")),
    ("openbsd", "OpenBSD", "bsd", "#f2ca30", ("openbsd", "open bsd")),
    ("netbsd", "NetBSD", "bsd", "#ff6600", ("netbsd", "net bsd")),
    ("dragonfly", "DragonFly BSD", "bsd", "#c32136", ("dragonfly",)),
    ("midnightbsd", "MidnightBSD", "bsd", "#1a1a1a", ("midnightbsd",)),
    ("ghostbsd", "GhostBSD", "bsd", "#2a6ebb", ("ghostbsd",)),
    ("hardenedbsd", "HardenedBSD", "bsd", "#ab2b28", ("hardenedbsd",)),
    ("nomadbsd", "NomadBSD", "bsd", "#2a6ebb", ("nomadbsd",)),
    ("hellosystem", "helloSystem", "bsd", "#555555", ("hellosystem", "hello system")),
    ("solaris", "Solaris", "other", "#e37820", ("solaris", "sunos")),
    ("illumos", "illumos", "other", "#e37820", ("illumos", "openindiana", "omnios", "smartos")),
    ("haiku", "Haiku", "other", "#6aa84f", ("haiku",)),
    ("minix", "MINIX", "other", "#e31c23", ("minix",)),
    ("plan9", "Plan 9", "other", "#888888", ("plan 9", "plan9")),
    ("reactos", "ReactOS", "other", "#0a7bbb", ("reactos",)),
    ("freedos", "FreeDOS", "other", "#000000", ("freedos", "free dos")),
    ("container", "Container", "container", "#2496ed", ("container", "docker")),
    ("linux", "Linux", "linux", "#333333", ("linux", "unix")),
    ("bsd", "BSD", "bsd", "#ab2b28", ("bsd",)),
    ("other", "Other", "other", "#666666", ()),
)

DISTROS = {ident: {"id": ident, "label": label, "family": family, "color": color, "aliases": aliases}
           for ident, label, family, color, aliases in _RAW}

OS_TYPES = tuple(d[0] for d in _RAW)

_ALIASES = []
for ident, _label, _family, _color, aliases in _RAW:
    for alias in aliases:
        _ALIASES.append((alias.lower(), ident))
_ALIASES.sort(key=lambda x: len(x[0]), reverse=True)


def _norm(text: str) -> str:
    return " ".join(str(text or "").lower().replace("_", " ").replace("/", " ").replace(".", " ").replace("-", " ").split())


def identify(*hints) -> str:
    text = _norm(" ".join(str(h) for h in hints if h))
    if not text:
        return "linux"
    padded = f" {text} "
    if any(tok in padded for tok in (" windows ", " win32 ", " win64 ", " win server ")) or text.startswith("win"):
        if "darwin" not in text:
            return "windows"
    if any(tok in text for tok in ("macos", "mac os", "darwin", " osx", "os x")):
        return "macos"
    for alias, ident in _ALIASES:
        needle = alias if alias.startswith(" ") or alias.endswith(" ") else alias
        if needle.strip() and needle in padded:
            return ident
        if alias in text:
            return ident
    if "bsd" in text:
        return "bsd"
    return "linux"


def family(os_name: str) -> str:
    info = DISTROS.get(os_name or "")
    if info:
        return info["family"]
    if os_name in ("windows", "macos", "linux", "bsd", "container", "other"):
        return os_name
    return "other"


def label(os_name: str) -> str:
    info = DISTROS.get(os_name or "")
    return info["label"] if info else (os_name or "Linux")


def is_windows(os_name: str) -> bool:
    return family(os_name) == "windows" or os_name == "windows"


def from_os_release(text: str) -> tuple:
    """Return (os id, pretty name) from uname / os-release output."""
    fields = {}
    rest = []
    for raw in str(text or "").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if "=" in line:
            key, value = line.split("=", 1)
            fields[key.strip()] = value.strip().strip('"').strip("'")
        else:
            rest.append(line)
    ident = (fields.get("ID") or "").strip().lower()
    pretty = fields.get("PRETTY_NAME") or fields.get("NAME") or " ".join(rest)
    if ident in DISTROS:
        return ident, pretty
    guessed = identify(ident, fields.get("ID_LIKE"), fields.get("PRETTY_NAME"),
                       fields.get("NAME"), *rest)
    return guessed, pretty
