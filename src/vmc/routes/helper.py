# Copyright (C) 2026 Lenik <vmcontacts@bodz.net>
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Small helpers invoked by OpenSSH."""

from __future__ import annotations

import json
import os
import socket
import sys
import threading


def askpass(prompt: str) -> int:
    from ..vault import Vault

    low = prompt.lower()
    if "yes/no" in low or "fingerprint" in low:
        return 1
    ref = os.environ.get("VMCONTACTS_ASKPASS_REF", "")
    secret = Vault().get(ref)
    if secret is None:
        return 1
    os.write(1, (secret + "\n").encode())
    return 0


def connect(path: str, host: str, port: int) -> int:
    from ..model import Hop
    from ..vault import Vault
    from . import Router

    with open(path) as f:
        hops = [Hop.from_dict(h) for h in json.load(f)]
    tunnel = Router(Vault(), lambda: {"ssh_multiplex": True}).open(hops, (host, port))
    try:
        sock = socket.create_connection((tunnel.host, tunnel.port), 15)
        sock.settimeout(None)

        def upstream() -> None:
            try:
                while True:
                    data = os.read(0, 65536)
                    if not data:
                        break
                    sock.sendall(data)
                sock.shutdown(socket.SHUT_WR)
            except OSError:
                pass

        threading.Thread(target=upstream, daemon=True).start()
        while True:
            data = sock.recv(65536)
            if not data:
                break
            os.write(1, data)
        return 0
    finally:
        tunnel.close()


def main(argv) -> int:
    if os.name == "nt":
        import msvcrt

        for fd in (0, 1):
            try:
                msvcrt.setmode(fd, os.O_BINARY)
            except OSError:
                pass
    try:
        if argv[1] == "askpass":
            return askpass(argv[2] if len(argv) > 2 else "")
        if argv[1] == "connect":
            return connect(argv[2], argv[3], int(argv[4]))
    except Exception as e:
        print(f"vmcontacts: {e}", file=sys.stderr)
        return 1
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
