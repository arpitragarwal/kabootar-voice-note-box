"""The box on a computer, with on-screen buttons.

    .venv/bin/python -m boxd.sim              fake relatives, this computer's mic and speaker
    .venv/bin/python -m boxd.sim --silent     fake relatives, no mic or speaker
    .venv/bin/python -m boxd.sim --whatsapp   real WhatsApp
"""
import argparse
import errno
import fcntl
import json
import shutil
import signal
import subprocess
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .archive import Archive
from .audio import DeviceAudio, SilentAudio, _tones, make_voice_note
from .box import Box
from .settings import Settings
from .transport import Incoming, Offline
from .whatsapp import DEFAULT_WACLI, WhatsApp

DEMO = [("Grandma", "+15550100001"), ("Grandpa", "+15550100002"),
        ("Nani", "+15550100003"), ("Nana", "+15550100004"),
        ("Auntie", "+15550100005"), ("Uncle", "+15550100006"),
        ("Mama", "+15550100007"), ("Papa", "+15550100008")]
PAGE = Path(__file__).with_name("sim.html")


class FakeRelatives:
    """Stands in for WhatsApp."""

    def __init__(self, folder):
        folder.mkdir(parents=True, exist_ok=True)
        self.folder, self.offline = folder, False
        self._waiting, self._lock = [], threading.Lock()

    def start(self):
        pass

    def stop(self):
        pass

    def status(self):
        return {"state": "offline" if self.offline else "connected"}

    def send_voice(self, to, ogg, seconds, waveform):
        if self.offline:
            raise Offline
        time.sleep(0.3)
        return uuid.uuid4().hex

    def find_sent(self, to, ogg, since, wa_id):
        if self.offline:
            raise Offline
        return None

    def fetch(self):
        if self.offline:
            raise Offline
        with self._lock:
            return list(self._waiting)

    def collect(self, incoming):
        return self.folder / f"{incoming.wa_id}.ogg"

    def ack(self, incoming):
        with self._lock:
            self._waiting.remove(incoming)

    def mark_heard(self, chat, wa_id):
        if self.offline:
            raise Offline

    def says(self, phone, text):
        """A relative records a voice note, spoken by the Mac's own voice if it has one."""
        import soundfile as sf
        wa_id = uuid.uuid4().hex
        wav, ogg = self.folder / f"{wa_id}.wav", self.folder / f"{wa_id}.ogg"
        if shutil.which("say"):
            subprocess.run(["say", "-o", str(wav), "--file-format=WAVE",
                            "--data-format=LEI16@24000", "-f", "-"],
                           input=text.encode(), check=True, timeout=30)
        else:
            sf.write(str(wav), _tones((440, 0.4), (554, 0.4), (659, 0.6)), 48000)
        make_voice_note(wav, ogg)
        wav.unlink()
        with self._lock:
            self._waiting.append(Incoming(phone, wa_id, (phone,), time.time()))


def snapshot(box):
    link = box.transport.status()
    return {**box.view, "link": link["state"], "real": not isinstance(box.transport, FakeRelatives),
            "offline": link["state"] != "connected", "quiet": box.cfg.is_quiet(time.time()),
            "people": [{"slot": p["slot"], "name": p["name"]} for p in box.store.people()],
            "waiting": box.store.unplayed_counts(),
            "sent": [{"id": r["id"], "to": r["name"], "status": r["status"],
                      "at": r["created_at"]} for r in box.store.outbox()]}


def make_server(box, port):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def reply(self, body, kind="application/json", code=200):
            if not isinstance(body, bytes):
                body = json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def local(self):
            """Stops a website from reaching the box through a made-up host name."""
            if self.headers.get("Host", "").split(":")[0] in ("localhost", "127.0.0.1"):
                return True
            self.reply({"error": "local only"}, code=403)

        def do_GET(self):
            if not self.local():
                return
            if self.path == "/":
                self.reply(PAGE.read_bytes(), "text/html; charset=utf-8")
            elif self.path == "/state":
                self.reply(snapshot(box))
            elif self.path.startswith("/sent/") and self.path[6:].isdigit():
                ogg = box.mailman.ogg_dir / f"{int(self.path[6:])}.ogg"
                if ogg.exists():
                    self.reply(ogg.read_bytes(), "audio/ogg")
                else:
                    self.reply({"error": "not found"}, code=404)
            else:
                self.reply({"error": "not found"}, code=404)

        def do_POST(self):
            if not self.local():
                return
            # Requiring JSON stops other websites from pressing buttons here.
            if self.headers.get("Content-Type") != "application/json":
                return self.reply({"error": "json only"}, code=415)
            try:
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
                if self.path in ("/press", "/release"):
                    box.events.put((self.path[1:], int(body["slot"])))
                elif self.path == "/says" and isinstance(box.transport, FakeRelatives):
                    person = box.store.person_at(int(body["slot"]))
                    box.transport.says(person["phone"], str(body["text"])[:500])
                elif self.path == "/offline" and isinstance(box.transport, FakeRelatives):
                    box.transport.offline = bool(body["on"])
                else:
                    return self.reply({"error": "not found"}, code=404)
            except Exception as e:
                return self.reply({"error": repr(e)}, code=400)
            self.reply({"ok": True})

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def claim(data: Path):
    """Two boxes on one folder would fight over its messages. Held until the program ends."""
    lock = open(data / "in-use", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        sys.exit(f"A box is already running on {data}. Stop it first (Ctrl-C in its terminal).")
    return lock


def main():
    ap = argparse.ArgumentParser(description="Kabootar on a computer")
    ap.add_argument("--silent", action="store_true", help="no speaker, and a 3-second hum instead of the mic")
    ap.add_argument("--whatsapp", action="store_true", help="real WhatsApp instead of fake relatives")
    ap.add_argument("--wacli", type=Path, default=DEFAULT_WACLI, help="where the wacli program is")
    ap.add_argument("--port", type=int, default=8737, help="on-screen buttons; this computer only")
    ap.add_argument("--settings-port", type=int, default=8780)
    ap.add_argument("--lan", action="store_true", help="let phones on this Wi-Fi open the settings page")
    ap.add_argument("--new-password", action="store_true", help="replace the settings page password")
    ap.add_argument("--archive", metavar="REMOTE:FOLDER", help="rclone destination, e.g. gdrive:Kabootar")
    ap.add_argument("--rclone", default="rclone", help="where the rclone program is")
    ap.add_argument("--data", type=Path, help="default: sim-data, or whatsapp-data with --whatsapp")
    args = ap.parse_args()
    # Separate folders, so fake relatives never mix with real ones.
    data = args.data or Path("whatsapp-data" if args.whatsapp else "sim-data")
    data.mkdir(parents=True, exist_ok=True)
    lock = claim(data)  # noqa: F841

    def make_audio(cfg):
        if not args.silent:
            return DeviceAudio(cfg)
        audio = SilentAudio(time.monotonic)
        audio.mic = _tones((300, 3.0))     # pretend he talks for 3 seconds
        return audio

    transport = WhatsApp(data, args.wacli) if args.whatsapp else FakeRelatives(data / "incoming")
    box = Box(data, transport, make_audio, people=() if args.whatsapp else DEMO, quiet=args.whatsapp)
    archive = Archive(box.store, data / "archive-batch", args.archive, args.rclone)
    try:
        port = args.port
        server = make_server(box, port)
        port = args.settings_port
        settings = Settings(box, archive, "0.0.0.0" if args.lan else "127.0.0.1", port)
    except OSError as e:
        if e.errno != errno.EADDRINUSE:
            raise
        sys.exit(f"Port {port} is already in use, probably by another box. "
                 f"To see what it is: lsof -nP -iTCP:{port} -sTCP:LISTEN")
    # Only now, so that a run which fails to start cannot use up the one showing.
    password = settings.new_password() if args.new_password else settings.first_password()
    for s in (server, settings.server):
        threading.Thread(target=s.serve_forever, daemon=True).start()
    archive.start()
    print(f"Buttons:  http://localhost:{args.port}")
    print(f"Settings: http://localhost:{args.settings_port}" + ("  (and from this Wi-Fi)" if args.lan else ""))
    if password:
        print(f"Settings password, shown only this once: {password}")
    print("Ctrl-C to stop", flush=True)
    signal.signal(signal.SIGTERM, lambda *_: box.stop())
    try:
        box.run()
    except KeyboardInterrupt:
        pass
    archive.stop()


if __name__ == "__main__":
    main()
