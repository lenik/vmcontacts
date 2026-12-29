#!/usr/bin/env python3
# Copyright (C) 2026 Lenik <vmcontacts@bodz.net>
# SPDX-License-Identifier: AGPL-3.0-or-later

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from pathlib import Path
from typing import TextIO

_here = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
_libdir = _here if (_here / "vmc").is_dir() else _here.parent / "share" / "vmcontacts"
if not (_libdir / "vmc").is_dir() and (_here.parent / "src" / "vmc").is_dir():
    _libdir = _here.parent / "src"
sys.path.insert(0, str(_libdir))

from vmc import plat  # noqa: E402
from vmc.i18n import _, init_i18n  # noqa: E402

VERSION = "@VERSION@"
if VERSION.startswith("@"):
    VERSION = "dev"


def version(out: TextIO) -> None:
    out.write(f"vmcontacts {VERSION}\n")
    out.write(_("Copyright (C) {year} {author}\n").format(year=2026, author="Lenik"))
    out.write(_("License AGPL-3.0-or-later: <https://www.gnu.org/licenses/agpl-3.0.html>\n"))
    out.write(_("This is free software: you are free to change and redistribute it.\n"))
    out.write(_("This project opposes AI exploitation and AI hegemony.\n"))
    out.write(
        _(
            "This project rejects mindless MIT-style licensing and politically naive "
            "BSD-style licensing.\n"
        )
    )
    out.write(_("There is NO WARRANTY, to the extent permitted by law.\n"))


class _VersionAction(argparse.Action):
    def __init__(self, option_strings, dest, **kwargs):
        super().__init__(option_strings, dest, nargs=0, default=argparse.SUPPRESS, **kwargs)

    def __call__(self, parser, namespace, values, option_string=None):
        version(sys.stdout)
        parser.exit(0)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="vmcontacts",
        description=_("Manage and connect to remote machines like contacts."),
        epilog=_("Report bugs to: <{email}>").format(email="vmcontacts@bodz.net"),
    )
    p.add_argument("-v", "--verbose", action="count", default=0, help=_("repeat for more verbose logging"))
    p.add_argument("-q", "--quiet", action="store_true", help=_("show less logging messages"))
    p.add_argument("--version", action=_VersionAction, help=_("output version information and exit"))
    p.add_argument("--home", help=_("use this data directory"))
    sub = p.add_subparsers(dest="cmd")

    s = sub.add_parser("list", help=_("list contacts"))
    s.add_argument("query", nargs="*", help=_("search query"))
    s.add_argument("--json", action="store_true", help=_("print JSON"))

    s = sub.add_parser("connect", help=_("connect to a contact or user@host"))
    s.add_argument("target")
    s.add_argument("-e", "--endpoint", type=int, default=1, help=_("endpoint number"))
    s.add_argument("--window", action="store_true", help=_("open a new terminal window"))

    s = sub.add_parser("status", help=_("probe contact states"))
    s.add_argument("query", nargs="*", help=_("search query"))
    s.add_argument("--json", action="store_true", help=_("print JSON"))

    s = sub.add_parser("import", help=_("import contacts"))
    s.add_argument("source", help="aws, aliyun, gcp, docker, proxmox, openstack, wireguard, ssh-config, remmina, json")
    s.add_argument("path", nargs="?", help=_("source file or directory"))
    s.add_argument("-a", "--account", help=_("provider account name"))
    s.add_argument("-g", "--group", default="", help=_("target group path"))
    s.add_argument("-o", "--option", action="append", default=[], metavar="KEY=VALUE", help=_("provider option"))
    s.add_argument("--address", choices=("auto", "public", "private"), default="auto", help=_("address preference"))
    s.add_argument("--secret-env", metavar="VAR", help=_("read the provider secret from this environment variable"))

    s = sub.add_parser("export", help=_("export contacts to JSON"))
    s.add_argument("path")

    s = sub.add_parser("power", help=_("start, stop or reboot a managed machine"))
    s.add_argument("target")
    s.add_argument("action", choices=("start", "stop", "reboot"))

    s = sub.add_parser("password", help=_("print a contact's stored or kdp-derived password"))
    s.add_argument("target")

    sub.add_parser("sync", help=_("sync contacts with the cloud backend"))
    return p


def _row(app, c) -> dict:
    from vmc import protocols

    e = c.primary
    return {
        "id": c.id,
        "name": c.name,
        "group": app.store.group_path(c.group),
        "os": c.os,
        "endpoint": protocols.get(e.protocol).describe(app.store.resolve(c, e)) if e else "",
        "state": c.state,
        "latency_ms": round(c.latency, 1),
        "tags": c.tags,
    }


def _print_rows(rows: list, as_json: bool) -> None:
    if as_json:
        print(json.dumps(rows, indent=2, ensure_ascii=False))
        return
    cols = ("name", "group", "state", "endpoint")
    widths = {k: max([len(k)] + [len(str(r[k])) for r in rows]) for k in cols}
    for r in rows:
        print("  ".join(str(r[k]).ljust(widths[k]) for k in cols).rstrip())


def cmd_list(app, a) -> int:
    from vmc.search import search

    cs = sorted(search(app.store, " ".join(a.query)), key=lambda c: c.name.lower())
    _print_rows([_row(app, c) for c in cs], a.json)
    return 0


def cmd_connect(app, a) -> int:
    from vmc.model import VmcError

    inline = not a.window
    try:
        c = app.store.find_contact(a.target)
    except VmcError:
        if any(ch in a.target for ch in ".@:") or a.target == "localhost":
            s = app.sessions.quick_connect(a.target, inline=inline)
        else:
            raise
    else:
        s = app.sessions.connect(c, a.endpoint - 1, inline=inline)
    try:
        while not s.done.wait(0.5):
            pass
    except KeyboardInterrupt:
        s.stop()
        s.done.wait(5)
    return s.status or 0


def cmd_status(app, a) -> int:
    import asyncio
    import time

    from vmc import providers
    from vmc.model import OFFLINE, STOPPED, StateSample, VmcError
    from vmc.search import search

    cs = sorted(search(app.store, " ".join(a.query)), key=lambda c: c.name.lower())
    mon = app.monitor
    pstates = {}
    for aid in {c.provider for c in cs if c.provider}:
        acc = app.store.accounts.get(aid)
        if acc:
            try:
                pstates[aid] = providers.create(acc, app).status()
            except VmcError as e:
                print(f"vmcontacts: {acc.name}: {e}", file=sys.stderr)

    async def run():
        sem = asyncio.Semaphore(max(1, int(mon.settings["concurrency"])))

        async def one(c):
            ps = pstates.get(c.provider, {}).get(c.external_id)
            if ps in (STOPPED, OFFLINE) or (ps and not mon._probeable(c)):
                return ps, 0.0
            async with sem:
                return await mon.probe(c)

        return await asyncio.gather(*(one(c) for c in cs))

    results = app.worker.submit(run()).result()
    now = time.time()
    for c, (st, lat) in zip(cs, results):
        c.state, c.latency, c.state_time = st, lat, now
    app.store.save_states(cs)
    app.store.add_samples([StateSample(c.id, now, c.state, c.latency) for c in cs])
    _print_rows([_row(app, c) for c in cs], a.json)
    return 0


def cmd_import(app, a) -> int:
    from vmc import backup, importer, providers
    from vmc.model import ProviderAccount, VmcError

    store = app.store
    group = store.ensure_group(a.group) if a.group else ""
    if a.source == "ssh-config":
        n = backup.import_ssh_config(store, a.path or "~/.ssh/config", group)
    elif a.source == "remmina":
        n = backup.import_remmina(store, a.path or "~/.local/share/remmina")
    elif a.source == "json":
        if not a.path:
            raise VmcError(_("A file path is required."))
        n = backup.import_file(store, a.path)
    else:
        cls = providers.get(a.source)
        name = a.account or cls.label
        acc = next((x for x in store.accounts.values() if x.name == name and x.kind == a.source), None)
        if acc is None:
            acc = ProviderAccount(name=name, kind=a.source, group=group, address=a.address)
        schema = {o.key: o for o in cls.options}
        for item in a.option:
            k, sep, v = item.partition("=")
            if not sep or k not in schema:
                raise VmcError(_("Unknown option {key}. Available: {keys}").format(key=k, keys=", ".join(schema)))
            kind = schema[k].kind
            if kind == "bool":
                v = v.lower() in ("1", "true", "yes", "on")
            elif kind == "contact" and v:
                v = store.find_contact(v).id
            acc.options[k] = v
        if a.secret_env:
            secret = os.environ.get(a.secret_env)
            if not secret:
                raise VmcError(_("Environment variable {name} is empty.").format(name=a.secret_env))
            acc.credential = app.vault.put(secret, acc.credential)
        machines = importer.discover(app, acc)
        store.save("accounts", acc)
        r = importer.apply(app, acc, machines)
        print(_("Imported {added}, updated {updated}, stale {stale}.").format(
            added=r.added, updated=r.updated, stale=r.stale))
        return 0
    print(_("Imported {n} contacts.").format(n=n))
    return 0


def cmd_export(app, a) -> int:
    from vmc import backup

    n = backup.export_file(app.store, a.path)
    print(_("Exported {n} contacts.").format(n=n))
    return 0


def cmd_power(app, a) -> int:
    app.power(app.store.find_contact(a.target), a.action)
    return 0


def cmd_password(app, a) -> int:
    print(app.password(app.store.find_contact(a.target)))
    return 0


def cmd_sync(app, a) -> int:
    from vmc import cloud

    r = cloud.sync(app)
    print(_("Synced {n} contacts (rev {rev}).").format(n=r["contacts"], rev=r["rev"]))
    return 0


COMMANDS = {
    "list": cmd_list,
    "connect": cmd_connect,
    "status": cmd_status,
    "import": cmd_import,
    "export": cmd_export,
    "power": cmd_power,
    "password": cmd_password,
    "sync": cmd_sync,
}


def main(argv: list) -> int:
    plat.setup()
    if len(argv) > 1 and argv[1] == "--helper":
        from vmc.routes import helper

        return helper.main([argv[0], *argv[2:]])
    if plat.MACOS:
        argv = [a for a in argv if not a.startswith("-psn_")]
    init_i18n(argv[0])
    args = build_parser().parse_args(argv[1:])
    level = logging.ERROR if args.quiet else (logging.DEBUG if args.verbose > 1 else logging.INFO if args.verbose else logging.WARNING)
    logging.basicConfig(level=level, format="%(levelname)s %(name)s: %(message)s")
    if args.home:
        os.environ["VMCONTACTS_HOME"] = args.home

    from vmc.app import App
    from vmc.model import VmcError

    if not args.cmd:
        try:
            from vmc.ui.main import run_gui
        except ImportError as e:
            if plat.WINDOWS or plat.MACOS:
                msg = _("vmcontacts: cannot load the graphical interface ({error}). Install wxPython.")
            else:
                msg = _("vmcontacts: cannot load the graphical interface ({error}). Install python3-wxgtk4.0.")
            print(msg.format(error=e), file=sys.stderr)
            return 1
        return run_gui(App(), VERSION)

    app = App()
    try:
        return COMMANDS[args.cmd](app, args)
    except (VmcError, OSError) as e:
        print(f"vmcontacts: {e}", file=sys.stderr)
        return 1
    finally:
        app.close()


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
