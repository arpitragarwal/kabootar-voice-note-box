"""WhatsApp, through wacli (https://wacli.sh), a separate program.

One `wacli sync` stays connected for as long as the box runs. Sending,
downloading and blue ticks are short `wacli` commands that hand their work to
it. New messages are read straight from wacli's own database, read-only; that
layout can change between releases, so only the version tested here is accepted.

How a send is settled when its confirmation gets lost:
- wacli writes the message id to `local_send_intents` just before sending, and
  moves it to `messages` once WhatsApp confirms. No new id means it never left.
- An id with no confirmation may or may not have gone out. A delivery receipt
  for it proves it did. wacli's database drops those receipts but its webhook
  reports them, so we listen for them on this machine only.
"""
import hashlib
import hmac
import json
import os
import re
import secrets
import signal
import sqlite3
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .audio import flush_to_disk
from .transport import Incoming, NotSent, NotYet, Offline, Rejected, Unsure

VERSION = "0.29.0"
DEFAULT_WACLI = Path(__file__).parent.parent / ".tools" / f"wacli-{VERSION}" / "wacli"

SEND_TIMEOUT_S = 180
RECEIPT_WAIT_S = 600        # how long an unconfirmed message may still turn out delivered
SETTLE_S = 60               # after reconnecting, time for held-back receipts to arrive
LOOK_BACK_S = 90 * 86400
PHONE, LID = "@s.whatsapp.net", "@lid"


class WacliError(Exception):
    pass


def to_jid(identity):
    """"+15551234567" -> "15551234567@s.whatsapp.net"; hidden ids pass through."""
    return identity if "@" in identity else re.sub(r"\D", "", identity) + PHONE


def from_jid(jid):
    user, _, server = jid.partition("@")
    user = user.split(":")[0]           # drop the device number
    return f"+{user}" if server == "s.whatsapp.net" else f"{user}@{server}"


def last_json(text):
    for line in reversed(text.splitlines()):
        try:
            found = json.loads(line)
        except ValueError:
            continue
        if isinstance(found, dict):
            return found
    return None


def wacli_version(wacli):
    """Such as "0.29.0", or None if it does not run."""
    try:
        said = subprocess.run([str(wacli), "--version"], capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return (said.stdout.split() or [None])[-1]


class WhatsApp:
    def __init__(self, folder: Path, wacli: Path = DEFAULT_WACLI, log=print, clock=time.time):
        self.folder, self.wacli, self.log, self.clock = Path(folder), Path(wacli), log, clock
        self.wa_dir = self.folder / "wacli"
        self.incoming = self.folder / "incoming"
        for d in (self.folder, self.wa_dir, self.incoming):
            d.mkdir(parents=True, exist_ok=True)
            d.chmod(0o700)              # whoever has these files can be the box on WhatsApp
        self._pidfile = self.folder / "wacli.pid"
        self._lock = threading.RLock()
        self._notes = sqlite3.connect(self.folder / "link.db", check_same_thread=False,
                                      isolation_level=None)
        self._notes.executescript(
            "PRAGMA journal_mode=WAL;"
            "CREATE TABLE IF NOT EXISTS done (chat TEXT, wa_id TEXT, PRIMARY KEY (chat, wa_id));"
            "CREATE TABLE IF NOT EXISTS receipts (wa_id TEXT PRIMARY KEY, at REAL NOT NULL);")
        self._done = set(self._notes.execute("SELECT chat, wa_id FROM done"))
        self._people = {}               # jid -> (identities, look up again after)
        self._fetches = {}              # (chat, wa_id) -> (failed tries, try again after)
        self._state = {"state": "offline"}
        self._connected_at = None
        self._pair_phone = None
        self._child = self._thread = self._server = None
        self._stop, self._wake = threading.Event(), threading.Event()

    # running wacli
    def start(self):
        self._stop_leftover()
        self._listen()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        self._wake.set()
        self._end_child()
        if self._thread:
            self._thread.join(timeout=15)
        if self._server:
            self._server.shutdown()
            self._server.server_close()
            self._server = None

    def status(self):
        with self._lock:
            return dict(self._state)

    def _set(self, state, **more):
        with self._lock:
            if state != self._state["state"]:
                self.log(f"WhatsApp: {state}" + (f" ({more['why']})" if more.get("why") else ""))
            self._connected_at = (self._connected_at or self.clock()) if state == "connected" else None
            self._state = {"state": state, **more}

    def _command(self, *args, write, timeout):
        return [str(self.wacli), "--json", f"--store={self.wa_dir}", f"--timeout={timeout}s",
                *([] if write else ["--read-only"]), *args]

    def _call(self, *args, write=False, timeout=30):
        """Runs one command and returns its data."""
        try:
            done = subprocess.run(self._command(*args, write=write, timeout=timeout),
                                  capture_output=True, text=True, stdin=subprocess.DEVNULL,
                                  timeout=timeout + 15)
        except (OSError, subprocess.TimeoutExpired) as e:
            raise WacliError(f"wacli did not finish: {type(e).__name__}") from e
        reply = last_json(done.stdout) if done.returncode == 0 else last_json(done.stderr)
        if done.returncode or not reply or not reply.get("success"):
            raise WacliError((reply or {}).get("error") or f"wacli stopped with code {done.returncode}")
        return reply["data"]

    def _run(self):
        pause = 5
        while not self._stop.is_set():
            self._wake.clear()
            try:
                if not self._right_version():
                    pause = 60
                elif self._pair_phone:
                    self._pair()
                # Allowed to write, because a plug pulled at a bad moment leaves wacli's
                # database needing a repair, and this is the first thing to open it.
                elif not self._call("auth", "status", write=True)["authenticated"]:
                    self._set("unlinked", why=self.status().get("why", ""))
                    pause = 30
                else:
                    pause = 5 if self._sync() else min(300, pause * 2)
            except Exception as e:
                self._set("offline", why=str(e))
                pause = min(300, pause * 2)
            if not self._pair_phone:
                self._wake.wait(pause)

    def _right_version(self):
        found = wacli_version(self.wacli)
        if found == VERSION:
            return True
        self._set("broken", why=f"needs wacli {VERSION}, found {found or 'none'} at {self.wacli}")
        return False

    def _sync(self):
        """Stays here while connected. True if it got through at all."""
        reached = False
        port = self._server.server_address[1]
        for event, data in self._follow(
                "sync", "--follow", "--events", "--max-reconnect=0", "--stale-threshold=2m",
                f"--webhook=http://127.0.0.1:{port}/", "--webhook-allow-private",
                "--webhook-events=receipt", f"--webhook-secret-file={self.folder / 'webhook.key'}"):
            if event == "connected":
                reached = True
                self._set("connected")
            elif event in ("disconnected", "reconnecting", "stale", "stream_replaced"):
                self._set("offline")
            elif event == "logged_out":
                self._set("unlinked", why=f"WhatsApp logged the box out: {data.get('reason', '')}")
            elif event == "error":
                self._set("offline", why=data.get("message", ""))
        if self.status()["state"] == "connected":
            self._set("offline")
        return reached

    def _follow(self, *args):
        """Runs a long command, yielding (event, data) until it ends."""
        with self._lock:
            if self._stop.is_set():
                return
            child = self._child = subprocess.Popen(
                self._command(*args, write=True, timeout=300), stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, errors="replace")
        self._pidfile.write_text(str(child.pid))
        try:
            for line in child.stderr:
                note = last_json(line)
                if note and "event" in note:
                    yield note["event"], note.get("data") or {}
        finally:
            self._end_child()
            child.stderr.close()
            self._pidfile.unlink(missing_ok=True)

    def _end_child(self):
        child = self._child
        if child and child.poll() is None:
            child.terminate()
            try:
                child.wait(10)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()

    def _stop_leftover(self):
        """If the box crashed, its wacli may still be running and would block a new one."""
        try:
            pid = int(self._pidfile.read_text())
        except (OSError, ValueError):
            return
        def ours():
            what = subprocess.run(["ps", "-ww", "-p", str(pid), "-o", "command="],
                                  capture_output=True, text=True).stdout
            return f"--store={self.wa_dir}" in what

        for sig in (signal.SIGTERM, signal.SIGKILL):
            if ours():
                os.kill(pid, sig)
            deadline = time.monotonic() + 5
            while ours() and time.monotonic() < deadline:
                time.sleep(0.1)
        self._pidfile.unlink(missing_ok=True)

    # linking
    def pair(self, phone):
        """Asks WhatsApp for a code to type on the phone that holds `phone`."""
        if self.status()["state"] != "unlinked":
            raise ValueError("The box can only be linked while it is not linked.")
        self._pair_phone = phone
        self._set("pairing", code=None)
        self._wake.set()

    def _pair(self):
        phone, self._pair_phone = self._pair_phone, None
        try:
            self._call("auth", "logout", write=True, timeout=60)    # clears a dead session
        except WacliError:
            pass
        why = ""
        for event, data in self._follow("auth", f"--phone={phone}", "--events",
                                        "--history-days=30", "--idle-exit=20s"):
            if event == "pair_code":
                self._set("pairing", code=data.get("code"))
            elif event == "connected":
                self._set("pairing", code=None)
            elif event == "error":
                why = data.get("message", "")
        if self._call("auth", "status")["authenticated"]:
            self._set("offline")
        else:
            self._set("unlinked", why=why or "The code was not used in time.")
        self._wake.set()

    # delivery receipts, from wacli on this machine
    def _listen(self):
        secret = self.folder / "webhook.key"
        if not secret.exists():
            fd = os.open(secret, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w") as f:
                f.write(secrets.token_hex(32))
        key, link = secret.read_text().strip().encode(), self

        class Handler(BaseHTTPRequestHandler):
            timeout = 10

            def log_message(self, *_):
                pass

            def do_POST(self):
                size = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(size) if 0 < size < 1_000_000 else b""
                proof = "sha256=" + hmac.new(key, body, hashlib.sha256).hexdigest()
                ok = hmac.compare_digest(proof, self.headers.get("X-Wacli-Signature") or "")
                if ok:
                    link._receipt(json.loads(body))
                self.send_response(200 if ok else 403)
                self.send_header("Content-Length", "0")
                self.end_headers()

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    def _receipt(self, note):
        if note.get("EventType") != "receipt" or note.get("IsFromMe"):
            return
        now = self.clock()
        with self._lock:
            self._notes.executemany("INSERT OR IGNORE INTO receipts VALUES (?,?)",
                                    [(str(i), now) for i in note.get("MessageIDs") or []])
            self._notes.execute("DELETE FROM receipts WHERE at<?", (now - 30 * 86400,))

    def _has_receipt(self, wa_id):
        with self._lock:
            return bool(self._notes.execute("SELECT 1 FROM receipts WHERE wa_id=?",
                                            (wa_id,)).fetchone())

    # reading wacli's database
    def _query(self, sql, *args):
        path = self.wa_dir / "wacli.db"
        if not path.exists():
            return []
        db = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=10)
        try:
            db.row_factory = sqlite3.Row
            return db.execute(sql, args).fetchall()
        finally:
            db.close()

    def _jids(self, identity):
        """Every chat id wacli might file this person under."""
        jid = to_jid(identity)
        return sorted({jid, *map(to_jid, self._identities([jid])[jid])})

    def _identities(self, jids):
        """jid -> (phone, hidden id), as far as WhatsApp has told us which belong together."""
        now = self.clock()
        ask = [j for j in jids if self._people.get(j, ((), 0))[1] <= now]
        if ask:
            try:
                found = {r["input"]: r for r in self._call("contacts", "resolve", *ask)}
            except WacliError:
                found = {}
            for jid in ask:
                r = found.get(jid, {})
                names = [from_jid(jid)]
                names += [from_jid(r[k]) for k in ("jid", "lid") if r.get(k)]
                self._people[jid] = (tuple(dict.fromkeys(names)),
                                     now + (86400 if r.get("resolved") else 300))
        return {j: self._people[j][0] for j in jids}

    # sending
    def _need_link(self):
        if self.status()["state"] != "connected" or not (self.wa_dir / ".send.sock").exists():
            raise Offline

    def _intents(self, jids, since=0):
        """Ids given to messages whose sending was never confirmed, newest first."""
        marks = ",".join("?" * len(jids))
        return {r["msg_id"]: r["created_at"] for r in self._query(
            f"SELECT msg_id, created_at FROM local_send_intents WHERE chat_jid IN ({marks}) "
            "AND created_at>=? ORDER BY created_at DESC, rowid DESC", *jids, int(since))}

    def _confirmed(self, ogg):
        """The id of a sent message with exactly this sound in it."""
        try:
            digest = hashlib.sha256(Path(ogg).read_bytes()).digest()
        except OSError:
            return None
        rows = self._query("SELECT msg_id FROM messages WHERE from_me=1 AND file_sha256=?", digest)
        return rows[0]["msg_id"] if rows else None

    def send_voice(self, to, ogg, seconds, waveform):
        self._need_link()
        jids = self._jids(to)
        before = self._intents(jids)
        try:
            return self._call("send", "voice", f"--to={to_jid(to)}", f"--file={Path(ogg).resolve()}",
                              f"--seconds={seconds}", "--waveform=" + ",".join(map(str, waveform)),
                              write=True, timeout=SEND_TIMEOUT_S)["id"]
        except WacliError as e:
            if wa_id := self._confirmed(ogg):
                return wa_id
            new = [i for i in self._intents(jids) if i not in before]
            refused = re.search(r"server returned error (\d+)", str(e))
            if refused and int(refused[1]) < 500 and refused[1] != "429":
                raise Rejected(f"WhatsApp refused it (error {refused[1]})") from e
            if new and not refused:
                raise Unsure(new[0], str(e)) from e
            raise NotSent(str(e)) from e

    def find_sent(self, to, ogg, since, wa_id):
        if done := self._confirmed(ogg):
            return done
        open_sends = self._intents(self._jids(to), since)
        if wa_id is None:               # the box stopped mid-send, so the newest one is it
            wa_id = next(iter(open_sends), None)
            if wa_id is None:
                return None
        if self._has_receipt(wa_id):
            return wa_id
        with self._lock:
            up_since = self._connected_at
        if up_since is None:
            raise Unsure(wa_id, "waiting for WhatsApp to reconnect")
        if self.clock() < max(open_sends.get(wa_id, since) + RECEIPT_WAIT_S, up_since + SETTLE_S):
            raise Unsure(wa_id, "waiting to see if it was delivered")
        return None

    def mark_heard(self, chat, wa_id):
        self._need_link()
        self._call("chats", "mark-read", f"--chat={chat}", f"--through-message-id={wa_id}",
                   "--receipts", write=True, timeout=60)

    # receiving
    def fetch(self):
        rows = [r for r in self._query(
            "SELECT chat_jid, msg_id, sender_jid, sender_name, ts FROM messages "
            "WHERE ts>? AND from_me=0 AND media_type='audio' AND deleted_at IS NULL AND revoked=0 "
            "AND (chat_jid LIKE '%@s.whatsapp.net' OR chat_jid LIKE '%@lid') ORDER BY ts, rowid",
            int(self.clock() - LOOK_BACK_S)) if (r["chat_jid"], r["msg_id"]) not in self._done]
        who = self._identities(sorted({r["chat_jid"] for r in rows}))
        return [Incoming(r["chat_jid"], r["msg_id"], who[r["chat_jid"]], float(r["ts"]),
                         r["sender_name"] or "") for r in rows]

    def collect(self, incoming):
        # The sender's phone picks the id, so it never becomes part of a path.
        key = (incoming.chat, incoming.wa_id)
        path = self.incoming / (hashlib.sha256("\0".join(key).encode()).hexdigest()[:32] + ".ogg")
        if path.exists():
            return path
        tries, after = self._fetches.get(key, (0, 0))
        if self.clock() < after:
            raise NotYet
        part = path.with_suffix(".part")
        # Later tries ask the sender's phone, by way of ours, to upload it again.
        again = tries >= 3
        try:
            self._call("media", "download", f"--chat={incoming.chat}", f"--id={incoming.wa_id}",
                       f"--output={part.resolve()}", "--max-size-mb=50",
                       *(["--retry-on-phone"] if again else []), write=again, timeout=60)
            flush_to_disk(part)
            part.replace(path)
        except (WacliError, OSError) as e:
            self._fetches[key] = (tries + 1, self.clock() + min(3600, 15 * 2 ** min(tries, 10)))
            self.log(f"could not download a voice note (try {tries + 1}): {e}")
            raise NotYet from e
        self._fetches.pop(key, None)
        return path

    def ack(self, incoming):
        key = (incoming.chat, incoming.wa_id)
        with self._lock:
            self._notes.execute("INSERT OR IGNORE INTO done VALUES (?,?)", key)
            self._done.add(key)
