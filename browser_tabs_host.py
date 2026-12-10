#!/usr/bin/python3
"""Native messaging host for the "Delilah Tabs" browser extension (browser-extension/).

The browser starts this when the extension connects. It relays small JSON commands from Delilah
(over a private UNIX socket, $XDG_RUNTIME_DIR/delilah-tabs-<browser pid>.sock) to the extension
and returns its reply. Standard library only: the browser runs it with the system Python.
"""
import json
import os
import socket
import struct
import sys
import threading
import itertools

RUNDIR = os.environ.get("XDG_RUNTIME_DIR") or f"/tmp/delilah-{os.getuid()}"
SOCK = os.path.join(RUNDIR, f"delilah-tabs-{os.getppid()}.sock")

_out_lock = threading.Lock()
_waiting: dict[int, tuple[threading.Event, list]] = {}
_ids = itertools.count(1)


def _send(msg: dict):
    data = json.dumps(msg).encode()
    with _out_lock:
        sys.stdout.buffer.write(struct.pack("<I", len(data)) + data)
        sys.stdout.buffer.flush()


def _read_browser():
    """Replies from the extension. When the browser closes stdin, exit."""
    while True:
        head = sys.stdin.buffer.read(4)
        if len(head) < 4:
            break
        (n,) = struct.unpack("<I", head)
        try:
            msg = json.loads(sys.stdin.buffer.read(n))
        except Exception:
            continue
        ev = _waiting.get(msg.get("id"))
        if ev:
            ev[1].append(msg)
            ev[0].set()
    try:
        os.unlink(SOCK)
    except OSError:
        pass
    os._exit(0)


def _serve_client(conn: socket.socket):
    with conn:
        conn.settimeout(3)
        try:
            req = json.loads(conn.makefile().readline() or "{}")
        except Exception:
            return
        mid = next(_ids)
        ev = (threading.Event(), [])
        _waiting[mid] = ev
        req["id"] = mid
        _send(req)
        got = ev[0].wait(2.5)
        _waiting.pop(mid, None)
        reply = ev[1][0] if got and ev[1] else {"ok": False, "error": "browser did not answer"}
        try:
            conn.sendall((json.dumps(reply) + "\n").encode())
        except OSError:
            pass


def main():
    os.makedirs(RUNDIR, exist_ok=True)
    try:
        os.unlink(SOCK)
    except OSError:
        pass
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(SOCK)
    os.chmod(SOCK, 0o600)
    srv.listen(4)
    threading.Thread(target=_read_browser, daemon=True).start()
    while True:
        conn, _ = srv.accept()
        threading.Thread(target=_serve_client, args=(conn,), daemon=True).start()


if __name__ == "__main__":
    main()
