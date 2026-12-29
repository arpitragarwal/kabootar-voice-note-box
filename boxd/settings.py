"""The parents' page: every voice note, people, volume, quiet hours, linking.

Meant for the home Wi-Fi only. It is plain http, so anyone who can watch the
network's traffic could read the password and hear what is played; never forward
this port to the internet.
"""
import functools
import hashlib
import hmac
import ipaddress
import json
import re
import secrets
import socket
import sqlite3
import threading
import time
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import soundfile as sf

from .audio import make_mp3
from .buttons import PINS

PAGE = Path(__file__).with_name("settings.html")
BUTTONS = len(PINS)
STAY_IN_S = 30 * 86400
TRIES, COOL_DOWN_S = 5, 60
NOTES = 40         # voice notes sent to the page at a time
HOME = "::"        # as the host: everyone on the home network


class Refused(Exception):
    """Shown to the parent as it is."""


def _hash(password, salt):
    return hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=2**14, r=8, p=1).hex()


def _save_password(store, password):
    salt = secrets.token_hex(16)
    store.save_setting("password", {"salt": salt, "hash": _hash(password, salt)})


def new_password(store):
    password = "-".join("".join(secrets.choice("abcdefghjkmnpqrstuvwxyz23456789")
                                for _ in range(4)) for _ in range(3))
    _save_password(store, password)
    return password


@functools.lru_cache(maxsize=5000)
def _seconds(path):
    """How long a voice note is. None if its file is gone or broken."""
    try:
        return round(sf.info(path).duration, 1)
    except Exception:
        return None


def clean_phone(text):
    text = str(text).strip()
    digits = re.sub(r"[\s().-]", "", text)
    if not re.fullmatch(r"\+[1-9]\d{7,14}", digits):
        raise Refused("Start the number with + and the country code, like +1 555 010 0001.")
    return digits


class HomeServer(ThreadingHTTPServer):
    """Answers on IPv6 as well as IPv4.

    The box's name leads to both, and Firefox sometimes tries only IPv6.
    """
    address_family = socket.AF_INET6

    def server_bind(self):
        self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
        super().server_bind()

    def verify_request(self, request, client_address):
        """Turns away IPv6 visitors from outside the home.

        The router hides the box's IPv4 address from the internet, but maybe not its
        IPv6 ones. Everyone on the same network shares the first half of theirs.
        """
        try:
            visitor, box = (ipaddress.IPv6Address(a[0]) for a in (client_address, request.getsockname()))
        except Exception:         # already hung up. An error here would stop the page for everyone
            return False
        return visitor.ipv4_mapped is not None or int(visitor) >> 64 == int(box) >> 64


class Settings:
    def __init__(self, box, archive, host, port, clock=time.time):
        self.box, self.store, self.archive, self.clock = box, box.store, archive, clock
        self._sessions, self._misses, self._lock = {}, [], threading.Lock()
        # Phones ask for one voice note in several pieces.
        self._mp3, self._mp3_lock = functools.lru_cache(maxsize=4)(make_mp3), threading.Lock()
        self.server = self._make_server(host, port)

    # password
    def first_password(self):
        """Makes one on the very first run. None after that."""
        return None if self.store.setting("password") else self.new_password()

    def new_password(self):
        password = new_password(self.store)
        self._sign_everyone_out()
        return password

    def _sign_everyone_out(self):
        with self._lock:
            self._sessions.clear()

    def _check(self, password):
        with self._lock:
            now = self.clock()
            self._misses = [t for t in self._misses if t > now - COOL_DOWN_S]
            if len(self._misses) >= TRIES:
                raise Refused("Too many wrong passwords. Wait a minute.")
            self._misses.append(now)      # counted first, so parallel guesses gain nothing
        saved = self.store.setting("password")
        if not hmac.compare_digest(_hash(str(password)[:200], saved["salt"]), saved["hash"]):
            raise Refused("Wrong password.")
        with self._lock:
            self._misses.clear()

    def _new_session(self):
        token = secrets.token_urlsafe(32)
        with self._lock:
            self._sessions[token] = self.clock() + STAY_IN_S
        return token

    def _signed_in(self, token):
        with self._lock:
            return self._sessions.get(token, 0) > self.clock()

    # what the page shows
    def state(self):
        strangers = {}
        for m in self.box.mailman.strangers:
            strangers[m.sender] = {"ids": list(m.sender), "name": m.name, "at": m.sent_at,
                                   "count": strangers.get(m.sender, {}).get("count", 0) + 1}
        return {"link": self.box.transport.status(), "archive": self.archive.status(),
                "config": self.box.cfg.as_dict(), "quiet": self.box.cfg.is_quiet(self.clock()),
                "buttons": BUTTONS,
                "people": [{k: p[k] for k in ("id", "name", "slot", "phone", "lid")}
                           for p in self.store.people()],
                "removed": [dict(p) for p in self.store.removed_people()],
                "strangers": sorted(strangers.values(), key=lambda s: -s["at"])[:10]}

    def notes(self, query):
        """One page of the log: ?person=ID&before=AT,WAY,ID, both optional."""
        try:
            person = int(query["person"]) if "person" in query else None
            before = None
            if "before" in query:
                at, way, row_id = query["before"].split(",")
                before = float(at), way, int(row_id)
        except ValueError as e:
            raise Refused("Bad request.") from e
        rows = self.store.log(NOTES + 1, person, before)
        return {"more": len(rows) > NOTES,
                "notes": [{**{k: r[k] for k in ("way", "id", "name", "at", "status", "why", "heard_at")},
                           "seconds": _seconds(r["path"])} for r in rows[:NOTES]]}

    def sound(self, way, row_id):
        """A voice note as MP3, or None. Listening here changes nothing on the box."""
        path = self.store.log_file(way, row_id)
        try:
            with self._mp3_lock:
                return self._mp3(path) if path else None
        except Exception:
            return None

    # what the page can do
    def do(self, action, body):
        handler = {"config": self.box.configure, "person": self._person, "remove": self._remove,
                   "pair": self._pair, "retry": lambda b: self.store.retry_failed(int(b["id"])),
                   "password": self._change_password}.get(action)
        if not handler:
            raise Refused("Unknown action.")
        try:
            handler(body)
        except (KeyError, TypeError, AttributeError) as e:
            raise Refused("Something was missing from that request.") from e
        except ValueError as e:
            raise Refused(str(e)) from e

    def _person(self, body):
        name = " ".join(str(body["name"]).split())[:40]
        slot = int(body["slot"])
        if not name:
            raise Refused("Give them a name.")
        if not 0 <= slot < BUTTONS:
            raise Refused("Choose a button.")
        lid = body.get("lid") or None
        if lid and not re.fullmatch(r"\d+@lid", str(lid)):
            raise Refused("That WhatsApp id is not valid.")
        phone = clean_phone(body["phone"]) if body.get("phone") else None
        if not (phone or lid):
            raise Refused("Add their phone number.")
        person_id = body.get("id")
        old = {p["id"]: p for p in self.store.people()}.get(person_id)
        if person_id is not None and not old:
            raise Refused("That person was already removed.")
        try:
            if old:
                # A new number is a new account, so the old hidden id no longer fits.
                self.store.edit_person(person_id, name, slot, phone,
                                       lid or (old["lid"] if phone == old["phone"] else None))
            else:
                self.store.add_person(name, slot, phone, lid)
        except sqlite3.IntegrityError as e:
            raise Refused("Someone else already has that button." if "slot" in str(e)
                          else "Someone else already has that number.") from e

    def _remove(self, body):
        self.store.remove_person(int(body["id"]))

    def _pair(self, body):
        if not hasattr(self.box.transport, "pair"):
            raise Refused("The simulator's fake relatives need no linking.")
        self.box.transport.pair(clean_phone(body["phone"]))

    def _change_password(self, body):
        self._check(body["old"])
        new = body["new"]
        if not isinstance(new, str) or not new.strip() or len(new) > 200:
            raise Refused("Type a new password, up to 200 characters.")
        _save_password(self.store, new)
        self._sign_everyone_out()

    def _make_server(self, host, port):
        settings = self

        class Handler(BaseHTTPRequestHandler):
            timeout = 20

            def log_message(self, *_):
                pass

            def reply(self, body, code=200, kind="application/json", headers=()):
                data = body if isinstance(body, bytes) else json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(data)))
                headers = {"Cache-Control": "no-store", **dict(headers)}
                self.send_header("X-Frame-Options", "DENY")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Referrer-Policy", "no-referrer")
                for name, value in headers.items():
                    self.send_header(name, value)
                try:
                    self.end_headers()
                    self.wfile.write(data)
                except ConnectionError:
                    self.close_connection = True      # phones often hang up early on sound

            def reply_sound(self, data):
                """iPhones only play sound from a server that can send part of a file."""
                size, start, end = len(data), 0, len(data) - 1
                asked = re.fullmatch(r"bytes=(\d{0,12})-(\d{0,12})", self.headers.get("Range", ""))
                headers = {"Accept-Ranges": "bytes", "Cache-Control": "private, max-age=3600"}
                if not asked or asked[0] == "bytes=-":
                    return self.reply(data, kind="audio/mpeg", headers=headers)
                if asked[1]:
                    start, end = int(asked[1]), min(int(asked[2] or end), end)
                else:
                    start = max(0, size - int(asked[2]))
                if start > end:
                    return self.reply(b"", 416, "audio/mpeg", {"Content-Range": f"bytes */{size}"})
                self.reply(data[start:end + 1], 206, "audio/mpeg",
                           {**headers, "Content-Range": f"bytes {start}-{end}/{size}"})

            def signed_in(self):
                cookies = SimpleCookie(self.headers.get("Cookie", ""))
                return "box" in cookies and settings._signed_in(cookies["box"].value)

            def do_GET(self):
                url = urlsplit(self.path)
                sound = re.fullmatch(r"/api/sound/(to|from)/(\d{1,12})", url.path)
                if url.path == "/":
                    self.reply(PAGE.read_bytes(), kind="text/html; charset=utf-8")
                elif url.path not in ("/api/state", "/api/notes") and not sound:
                    self.reply({"error": "Not found."}, 404)
                elif not self.signed_in():
                    self.reply({"error": "Sign in first."}, 401)
                elif sound:
                    data = settings.sound(sound[1], int(sound[2]))
                    self.reply_sound(data) if data else self.reply({"error": "Not found."}, 404)
                elif url.path == "/api/notes":
                    try:
                        self.reply(settings.notes({k: v[0] for k, v in parse_qs(url.query).items()}))
                    except Refused as e:
                        self.reply({"error": str(e)}, 400)
                else:
                    self.reply(settings.state())

            def do_POST(self):
                size = int(self.headers.get("Content-Length") or 0)
                # Other websites cannot send JSON here without the browser asking us first.
                if self.headers.get("Content-Type") != "application/json" or not 0 < size < 65536:
                    return self.reply({"error": "Bad request."}, 400)
                raw = self.rfile.read(size)
                try:
                    body = json.loads(raw)
                    if not isinstance(body, dict):
                        raise Refused("Bad request.")
                    if self.path == "/api/login":
                        settings._check(body.get("password", ""))
                        cookie = (f"box={settings._new_session()}; HttpOnly; SameSite=Strict; "
                                  f"Path=/; Max-Age={STAY_IN_S}")
                        return self.reply({"ok": True}, headers={"Set-Cookie": cookie})
                    if not self.signed_in():
                        return self.reply({"error": "Sign in first."}, 401)
                    settings.do(self.path.removeprefix("/api/"), body)
                    self.reply({"ok": True})
                except (Refused, json.JSONDecodeError) as e:
                    self.reply({"error": str(e) if isinstance(e, Refused) else "Bad request."}, 400)

        if host != HOME:
            return ThreadingHTTPServer((host, port), Handler)
        if socket.has_dualstack_ipv6():
            return HomeServer((host, port), Handler)
        return ThreadingHTTPServer(("0.0.0.0", port), Handler)      # IPv6 is turned off here
