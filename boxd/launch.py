"""Starting and stopping, shared by the simulator and the box itself."""
import errno
import fcntl
import os
import signal
import socket
import sys
import threading
import time
from pathlib import Path

BEAT_S = 10


def claim(data: Path):
    """Two boxes on one folder would fight over its messages. Held until the program ends."""
    lock = open(data / "in-use", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        sys.exit(f"A box is already running on {data}. Stop it first.")
    return lock


def listen(make, port):
    """make(port), or a plain message if something else has that port."""
    try:
        return make(port)
    except OSError as e:
        if e.errno != errno.EADDRINUSE:
            raise
        sys.exit(f"Port {port} is already in use, probably by another box. "
                 f"To see what it is: lsof -nP -iTCP:{port} -sTCP:LISTEN")


def notify(message):
    """Tells systemd how the box is doing. Does nothing where there is no systemd."""
    path = os.environ.get("NOTIFY_SOCKET")
    if not path:
        return
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as s:
            s.sendto(message.encode(), "\0" + path[1:] if path.startswith("@") else path)
    except OSError as e:
        print(f"could not reach systemd: {e}")


def heartbeat():
    """If these stop because the box is stuck, systemd restarts it."""
    due = 0.0

    def beat():
        nonlocal due
        if time.monotonic() >= due:
            due = time.monotonic() + BEAT_S
            notify("WATCHDOG=1")
    return beat


def run(box, archive, *servers):
    """Runs until Ctrl-C or a stop signal."""
    signal.signal(signal.SIGTERM, lambda *_: box.stop())
    for s in servers:
        threading.Thread(target=s.serve_forever, daemon=True).start()
    archive.start()
    notify("READY=1")
    try:
        box.run(heartbeat())
    except KeyboardInterrupt:
        pass
    finally:
        archive.stop()
