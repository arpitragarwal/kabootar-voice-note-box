#!/usr/bin/env python3
"""Stands in for wacli 0.29.0: same commands, JSON, database columns and failures.

Tests steer it with control.json in the store folder. It logs every command to calls.log.
"""
import hashlib
import hmac
import json
import os
import signal
import sqlite3
import sys
import time
import urllib.request
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS messages (
  rowid INTEGER PRIMARY KEY AUTOINCREMENT, chat_jid TEXT NOT NULL, msg_id TEXT NOT NULL,
  sender_jid TEXT, sender_name TEXT, ts INTEGER NOT NULL, from_me INTEGER NOT NULL,
  media_type TEXT, file_sha256 BLOB, revoked INTEGER NOT NULL DEFAULT 0, deleted_at INTEGER,
  UNIQUE (chat_jid, msg_id));
CREATE TABLE IF NOT EXISTS local_send_intents (
  chat_jid TEXT NOT NULL, msg_id TEXT NOT NULL, created_at INTEGER NOT NULL,
  PRIMARY KEY (chat_jid, msg_id));
"""

argv = sys.argv[1:]
if argv == ["--version"]:
    print("wacli 0.29.0")
    sys.exit()
flags = dict(a[2:].split("=", 1) if "=" in a else (a[2:], True) for a in argv if a.startswith("--"))
words = [a for a in argv if not a.startswith("--")]
store = Path(flags["store"])
control = json.loads((store / "control.json").read_text()) if (store / "control.json").exists() else {}
db = sqlite3.connect(store / "wacli.db", isolation_level=None, timeout=10)
db.executescript("PRAGMA journal_mode=WAL;" + SCHEMA)
with open(store / "calls.log", "a") as f:
    f.write(json.dumps([*words, flags]) + "\n")


def reply(data):
    print(json.dumps({"success": True, "data": data, "error": None}))
    sys.exit(0)


def fail(error):
    print(json.dumps({"success": False, "data": None, "error": error}), file=sys.stderr)
    sys.exit(1)


def emit(event, data=None):
    print(json.dumps({"event": event, "data": data, "ts": 0}), file=sys.stderr, flush=True)


def sync():
    if not (store / "linked").exists():
        emit("error", {"message": "not authenticated; run `wacli auth`"})
        sys.exit(1)
    sock = store / ".send.sock"
    sock.touch()
    signal.signal(signal.SIGTERM, lambda *_: (sock.unlink(missing_ok=True), sys.exit(0)))
    emit("connected")
    done = set()
    while True:
        for f in sorted(store.glob("do-*.json")):
            if f.name in done:
                continue
            done.add(f.name)
            what = json.loads(f.read_text())
            if "receipt" in what:
                body = json.dumps({"EventType": "receipt", "MessageIDs": what["receipt"],
                                   "Type": "delivered", "IsFromMe": False}).encode()
                key = Path(flags["webhook-secret-file"]).read_text().strip().encode()
                if what.get("forged"):
                    key = b"guess"
                sig = "sha256=" + hmac.new(key, body, hashlib.sha256).hexdigest()
                try:
                    urllib.request.urlopen(urllib.request.Request(
                        flags["webhook"], body, {"X-Wacli-Signature": sig}), timeout=5)
                except OSError:
                    pass
            elif what["event"] == "logged_out":
                (store / "linked").unlink()
                emit("logged_out", {"reason": "device removed"})
                sys.exit(0)
            else:
                emit(what["event"])
        time.sleep(0.02)


def send():
    if not (store / ".send.sock").exists():
        fail("store is locked (another wacli is running?)")
    how = control.get("send", "ok")
    if how == "not dispatched":
        fail("request timed out in the send queue before dispatch; it was not sent")
    if how == "no upload":
        fail("failed to upload media: 503")
    n = db.execute("SELECT COALESCE(MAX(rowid),0)+1 FROM messages").fetchone()[0]
    wa_id, now = f"3EB0{n:04d}{time.time_ns() % 10**6:06d}", int(control.get("now", time.time()))
    db.execute("INSERT INTO local_send_intents VALUES (?,?,?)", (flags["to"], wa_id, now))
    if how == "lost":
        fail("message response: websocket not connected")
    if how.startswith("refused"):
        fail(f"server returned error {how.split()[1]}")
    digest = hashlib.sha256(Path(flags["file"]).read_bytes()).digest()
    db.execute("INSERT INTO messages (chat_jid,msg_id,ts,from_me,media_type,file_sha256) "
               "VALUES (?,?,?,1,'audio',?)", (flags["to"], wa_id, now, digest))
    db.execute("DELETE FROM local_send_intents WHERE msg_id=?", (wa_id,))
    if how == "answer lost":
        fail("no reply from the running sync process before the timeout; the voice_metadata "
             "may still have gone through, so check before retrying: i/o timeout")
    reply({"sent": True, "to": flags["to"], "id": wa_id})


def auth():
    if words[1:] == ["status"]:
        reply({"authenticated": (store / "linked").exists()})
    if words[1:] == ["logout"]:
        fail("not authenticated; run `wacli auth`")
    emit("auth_starting")
    emit("pair_code", {"phone": flags["phone"], "code": "ABCD-1234"})
    time.sleep(control.get("pair_wait", 0.4))
    if control.get("pair") == "refused":
        emit("error", {"message": "phone rejected the code"})
        sys.exit(1)
    emit("connected")
    (store / "linked").touch()


match words[:2]:
    case ["sync"]:
        sync()
    case ["send", "voice"]:
        send()
    case ["auth", *_]:
        auth()
    case ["contacts", "resolve"]:
        lids = control.get("lids", {})       # phone chat id -> hidden chat id
        phones = {v: k for k, v in lids.items()}
        reply([{"input": j, "jid": phones.get(j, "" if j.endswith("@lid") else j),
                "lid": lids.get(j, j if j.endswith("@lid") else ""),
                "resolved": j in lids or j in phones} for j in words[2:]])
    case ["media", "download"]:
        if control.get("media") == "broken" and "retry-on-phone" not in flags:
            fail("download failed: 403")
        Path(flags["output"]).write_bytes(Path(control["sound"]).read_bytes())
        reply({"downloaded": True})
    case ["chats", "mark-read"]:
        reply({"chat": flags["chat"], "receipts": 1})
    case _:
        fail(f"unknown command {words}")
