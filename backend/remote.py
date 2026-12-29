#!/usr/bin/env python3
# Copyright (C) 2026 Lenik <vmcontacts@bodz.net>
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Per-user SSH keys, activity history, and remote web sessions."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import select
import shutil
import socket
import struct
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Optional

WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
MAX_SESSIONS = 8

try:
    import paramiko
except ImportError:
    paramiko = None  # type: ignore


def _paramiko():
    global paramiko
    if paramiko is not None:
        return paramiko
    try:
        import sys

        extra = "/usr/lib/python3/dist-packages"
        if extra not in sys.path:
            sys.path.append(extra)
        import paramiko as mod

        paramiko = mod
        return paramiko
    except ImportError:
        return None


class WsConn:
    def __init__(self, sock: socket.socket) -> None:
        self.sock = sock
        self.sock.settimeout(60)
        self._lock = threading.Lock()
        self.closed = False

    def recv(self) -> Optional[tuple[int, bytes]]:
        hdr = self._read(2)
        if not hdr:
            return None
        opcode = hdr[0] & 0x0F
        masked = hdr[1] & 0x80
        length = hdr[1] & 0x7F
        if length == 126:
            ext = self._read(2)
            if not ext:
                return None
            length = struct.unpack("!H", ext)[0]
        elif length == 127:
            ext = self._read(8)
            if not ext:
                return None
            length = struct.unpack("!Q", ext)[0]
        mask = self._read(4) if masked else b""
        data = self._read(length) if length else b""
        if data is None:
            return None
        if masked and mask:
            data = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
        if opcode == 0x8:
            self.close()
            return None
        if opcode == 0x9:
            self.send(data, opcode=0xA)
            return self.recv()
        return opcode, data

    def send(self, data: bytes, opcode: int = 0x2) -> None:
        if self.closed:
            return
        if isinstance(data, str):
            data = data.encode("utf-8")
            opcode = 0x1
        header = bytearray()
        header.append(0x80 | opcode)
        n = len(data)
        if n < 126:
            header.append(n)
        elif n < 65536:
            header.append(126)
            header.extend(struct.pack("!H", n))
        else:
            header.append(127)
            header.extend(struct.pack("!Q", n))
        with self._lock:
            try:
                self.sock.sendall(header + data)
            except OSError:
                self.closed = True

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        try:
            self.sock.close()
        except OSError:
            pass

    def _read(self, n: int) -> Optional[bytes]:
        buf = b""
        while len(buf) < n:
            try:
                chunk = self.sock.recv(n - len(buf))
            except OSError:
                return None
            if not chunk:
                return None
            buf += chunk
        return buf


def accept_websocket(handler) -> Optional[WsConn]:
    key = handler.headers.get("Sec-WebSocket-Key")
    if not key:
        return None
    accept = base64.b64encode(hashlib.sha1((key + WS_GUID).encode()).digest()).decode()
    handler.send_response(101, "Switching Protocols")
    handler.send_header("Upgrade", "websocket")
    handler.send_header("Connection", "Upgrade")
    handler.send_header("Sec-WebSocket-Accept", accept)
    handler.end_headers()
    handler.close_connection = True
    return WsConn(handler.connection)


class Session:
    def __init__(self, sid: str, user_id: str, contact_id: str, kind: str) -> None:
        self.id = sid
        self.user_id = user_id
        self.contact_id = contact_id
        self.kind = kind
        self.created = time.time()
        self.client = None
        self.channel = None
        self.sftp = None
        self.tcp: Optional[socket.socket] = None
        self.procs: list[subprocess.Popen] = []
        self.vnc_port = 0
        self.display = ""
        self.lock = threading.Lock()

    def close(self) -> None:
        with self.lock:
            if self.channel is not None:
                try:
                    self.channel.close()
                except Exception:
                    pass
                self.channel = None
            if self.sftp is not None:
                try:
                    self.sftp.close()
                except Exception:
                    pass
                self.sftp = None
            if self.client is not None:
                try:
                    self.client.close()
                except Exception:
                    pass
                self.client = None
            if self.tcp is not None:
                try:
                    self.tcp.close()
                except OSError:
                    pass
                self.tcp = None
            for proc in self.procs:
                try:
                    proc.terminate()
                except Exception:
                    pass
            self.procs = []


class Remote:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.sessions: dict[str, Session] = {}
        self.lock = threading.RLock()
        self._display = 90
        self._vnc = 15900

    def user_dir(self, user_id: str) -> Path:
        path = self.root / "users" / user_id
        path.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(path, 0o700)
        except OSError:
            pass
        return path

    def ssh_dir(self, user_id: str) -> Path:
        path = self.user_dir(user_id) / "ssh"
        path.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(path, 0o700)
        except OSError:
            pass
        return path

    def drop_user(self, user_id: str) -> None:
        path = self.root / "users" / user_id
        if path.is_dir():
            shutil.rmtree(path, ignore_errors=True)
        with self.lock:
            for sid, sess in list(self.sessions.items()):
                if sess.user_id == user_id:
                    sess.close()
                    self.sessions.pop(sid, None)

    def list_ssh_keys(self, user_id: str) -> list:
        out = []
        for pub in sorted(self.ssh_dir(user_id).glob("*.pub")):
            name = pub.stem
            priv = pub.with_suffix("")
            out.append({
                "name": name,
                "public": pub.read_text(encoding="utf-8", errors="replace"),
                "has_private": priv.is_file(),
                "updated": pub.stat().st_mtime,
            })
        return out

    def put_ssh_key(self, user_id: str, name: str, public: str = "", private: str = "") -> dict:
        safe = _safe_name(name)
        if not safe:
            raise ValueError("Key name is required.")
        folder = self.ssh_dir(user_id)
        if public:
            (folder / f"{safe}.pub").write_text(public.strip() + "\n", encoding="utf-8")
        if private:
            dest = folder / safe
            dest.write_text(private if private.endswith("\n") else private + "\n", encoding="utf-8")
            os.chmod(dest, 0o600)
        if not public and not private:
            raise ValueError("Public or private key material is required.")
        return next(k for k in self.list_ssh_keys(user_id) if k["name"] == safe)

    def read_ssh_key(self, user_id: str, name: str, private: bool = False) -> str:
        safe = _safe_name(name)
        path = self.ssh_dir(user_id) / (safe if private else f"{safe}.pub")
        if not path.is_file():
            raise FileNotFoundError(name)
        return path.read_text(encoding="utf-8")

    def delete_ssh_key(self, user_id: str, name: str) -> bool:
        safe = _safe_name(name)
        folder = self.ssh_dir(user_id)
        gone = False
        for path in (folder / safe, folder / f"{safe}.pub"):
            if path.is_file():
                path.unlink()
                gone = True
        return gone

    def open_session(self, user_id: str, contact: dict, kind: str, endpoint: Optional[dict] = None) -> Session:
        with self.lock:
            mine = [s for s in self.sessions.values() if s.user_id == user_id]
            if len(mine) >= MAX_SESSIONS:
                raise ValueError("Too many open sessions.")
        ep = endpoint or _pick_endpoint(contact, kind)
        if ep is None:
            raise ValueError(f"No {kind} endpoint on this contact.")
        sid = hashlib.sha256(os.urandom(16)).hexdigest()[:16]
        sess = Session(sid, user_id, contact.get("id") or "", kind)
        if kind in ("ssh", "sftp", "files"):
            self._open_ssh(sess, ep, user_id)
        elif kind in ("vnc", "rdp"):
            self._open_display(sess, ep, kind)
        else:
            raise ValueError("Unsupported session type.")
        with self.lock:
            self.sessions[sid] = sess
        return sess

    def get_session(self, user_id: str, sid: str) -> Optional[Session]:
        with self.lock:
            sess = self.sessions.get(sid)
        if sess is None or sess.user_id != user_id:
            return None
        return sess

    def close_session(self, user_id: str, sid: str) -> bool:
        sess = self.get_session(user_id, sid)
        if sess is None:
            return False
        sess.close()
        with self.lock:
            self.sessions.pop(sid, None)
        return True

    def list_files(self, sess: Session, path: str) -> dict:
        sftp = self._sftp(sess)
        path = path or "."
        rows = []
        for attr in sftp.listdir_attr(path):
            rows.append({
                "name": attr.filename,
                "size": int(getattr(attr, "st_size", 0) or 0),
                "mtime": int(getattr(attr, "st_mtime", 0) or 0),
                "dir": bool(attr.st_mode and (attr.st_mode & 0o170000) == 0o040000),
            })
        rows.sort(key=lambda r: (not r["dir"], r["name"].lower()))
        return {"path": path, "entries": rows}

    def read_file(self, sess: Session, path: str) -> bytes:
        sftp = self._sftp(sess)
        with sftp.open(path, "rb") as fh:
            return fh.read()

    def write_file(self, sess: Session, path: str, data: bytes) -> None:
        sftp = self._sftp(sess)
        with sftp.open(path, "wb") as fh:
            fh.write(data)

    def pump_ssh(self, sess: Session, ws: WsConn) -> None:
        chan = sess.channel
        if chan is None:
            ws.close()
            return
        chan.settimeout(0.0)
        try:
            while not ws.closed:
                readable, _, _ = select.select([chan, ws.sock], [], [], 0.5)
                if chan in readable:
                    if chan.recv_ready():
                        data = chan.recv(32768)
                        if not data:
                            break
                        ws.send(data, opcode=0x2)
                    if chan.recv_stderr_ready():
                        data = chan.recv_stderr(32768)
                        if data:
                            ws.send(data, opcode=0x2)
                    if chan.exit_status_ready() and not chan.recv_ready():
                        break
                if ws.sock in readable:
                    got = ws.recv()
                    if got is None:
                        break
                    opcode, data = got
                    if opcode in (0x1, 0x2) and data:
                        if data[:1] == b"{" and opcode == 0x1:
                            try:
                                msg = json.loads(data.decode())
                            except ValueError:
                                chan.send(data)
                            else:
                                if msg.get("resize"):
                                    cols = int(msg.get("cols") or 80)
                                    rows = int(msg.get("rows") or 24)
                                    chan.resize_pty(width=cols, height=rows)
                                elif "data" in msg:
                                    chan.send(str(msg["data"]))
                        else:
                            chan.send(data)
        finally:
            ws.close()

    def pump_tcp(self, sess: Session, ws: WsConn) -> None:
        sock = sess.tcp
        if sock is None and sess.vnc_port:
            sock = socket.create_connection(("127.0.0.1", sess.vnc_port), timeout=8)
            sess.tcp = sock
        if sock is None:
            ws.close()
            return
        sock.settimeout(0.0)
        try:
            while not ws.closed:
                readable, _, _ = select.select([sock, ws.sock], [], [], 0.5)
                if sock in readable:
                    data = sock.recv(32768)
                    if not data:
                        break
                    ws.send(data, opcode=0x2)
                if ws.sock in readable:
                    got = ws.recv()
                    if got is None:
                        break
                    opcode, data = got
                    if opcode in (0x1, 0x2) and data:
                        sock.sendall(data)
        finally:
            ws.close()

    def _sftp(self, sess: Session):
        if sess.sftp is None:
            if sess.client is None:
                raise ValueError("SSH session is not connected.")
            sess.sftp = sess.client.open_sftp()
        return sess.sftp

    def _open_ssh(self, sess: Session, ep: dict, user_id: str) -> None:
        mod = _paramiko()
        if mod is None:
            raise ValueError("SSH support needs the paramiko module.")
        host = str(ep.get("host") or "")
        port = int(ep.get("port") or 22) or 22
        user = str(ep.get("user") or "root")
        secret = str(ep.get("credential") or "")
        if secret.startswith("kdp:"):
            raise ValueError("This password is derived by kdp. Set a stored password to connect from the web.")
        client = mod.SSHClient()
        known = self.user_dir(user_id) / "known_hosts"
        if known.is_file():
            client.load_host_keys(str(known))
        client.set_missing_host_key_policy(mod.AutoAddPolicy())
        kwargs: dict[str, Any] = {
            "hostname": host,
            "port": port,
            "username": user,
            "timeout": 12,
            "allow_agent": False,
            "look_for_keys": False,
        }
        keys = list(self.ssh_dir(user_id).glob("*"))
        pkeys = []
        for path in keys:
            if path.suffix == ".pub" or not path.is_file():
                continue
            for loader in (mod.Ed25519Key, mod.RSAKey, mod.ECDSAKey):
                try:
                    pkeys.append(loader.from_private_key_file(str(path)))
                    break
                except Exception:
                    continue
        if pkeys:
            kwargs["pkey"] = pkeys[0]
        if secret:
            kwargs["password"] = secret
        client.connect(**kwargs)
        client.save_host_keys(str(known))
        sess.client = client
        if sess.kind in ("ssh",):
            chan = client.invoke_shell(term="xterm-256color", width=120, height=32)
            sess.channel = chan

    def _open_display(self, sess: Session, ep: dict, kind: str) -> None:
        host = str(ep.get("host") or "")
        default_port = 5900 if kind == "vnc" else 3389
        port = int(ep.get("port") or default_port) or default_port
        if kind == "vnc":
            sess.tcp = socket.create_connection((host, port), timeout=10)
            return
        self._open_rdp(sess, host, port, ep)

    def _open_rdp(self, sess: Session, host: str, port: int, ep: dict) -> None:
        xvfb = shutil.which("Xvfb")
        x11vnc = shutil.which("x11vnc")
        freerdp = shutil.which("xfreerdp3") or shutil.which("xfreerdp")
        if not xvfb or not x11vnc or not freerdp:
            raise ValueError("Web RDP needs Xvfb, x11vnc, and FreeRDP on the server.")
        with self.lock:
            self._display += 1
            self._vnc += 1
            display = f":{self._display}"
            vnc_port = self._vnc
        user = str(ep.get("user") or "")
        password = str(ep.get("credential") or "")
        if password.startswith("kdp:"):
            password = ""
        xvfb_proc = subprocess.Popen(
            [xvfb, display, "-screen", "0", "1280x800x24", "-nolisten", "tcp"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        sess.procs.append(xvfb_proc)
        time.sleep(0.3)
        env = os.environ.copy()
        env["DISPLAY"] = display
        args = [
            freerdp,
            f"/v:{host}:{port}",
            "/cert:ignore",
            "/size:1280x800",
            "/bpp:24",
            "+clipboard",
        ]
        if user:
            args.append(f"/u:{user}")
        if password:
            args.append(f"/p:{password}")
        rdp_proc = subprocess.Popen(args, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        sess.procs.append(rdp_proc)
        vnc_proc = subprocess.Popen(
            [x11vnc, "-display", display, "-localhost", "-rfbport", str(vnc_port), "-nopw", "-forever", "-shared", "-quiet"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        sess.procs.append(vnc_proc)
        deadline = time.time() + 8
        last_err = None
        while time.time() < deadline:
            try:
                sess.tcp = socket.create_connection(("127.0.0.1", vnc_port), timeout=1)
                sess.vnc_port = vnc_port
                sess.display = display
                return
            except OSError as e:
                last_err = e
                time.sleep(0.2)
        sess.close()
        raise ValueError(f"RDP gateway did not start: {last_err}")


def _safe_name(name: str) -> str:
    out = "".join(ch for ch in (name or "").strip() if ch.isalnum() or ch in ("-", "_", "."))
    return out[:64]


def _pick_endpoint(contact: dict, kind: str) -> Optional[dict]:
    want = {"ssh": ("ssh", "sftp"), "sftp": ("sftp", "ssh"), "files": ("sftp", "ssh"),
            "vnc": ("vnc", "tigervnc"), "rdp": ("rdp",)}.get(kind, (kind,))
    for ep in contact.get("endpoints") or []:
        if (ep.get("protocol") or "") in want and ep.get("host"):
            return ep
    return None


REMOTE: Optional[Remote] = None


def remote() -> Remote:
    assert REMOTE is not None
    return REMOTE
