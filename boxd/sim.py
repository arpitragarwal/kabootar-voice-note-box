"""The box on a computer: on-screen buttons and fake relatives.

    .venv/bin/python -m boxd.sim            uses this computer's mic and speaker
    .venv/bin/python -m boxd.sim --silent   no mic or speaker
"""
import argparse
import json
import queue
import shutil
import subprocess
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .audio import DeviceAudio, SilentAudio, _tones, make_voice_note
from .config import Config
from .controller import Controller
from .mailman import Mailman
from .store import Store
from .transport import Incoming, Offline

DEMO = [("Grandma", "+15550100001"), ("Grandpa", "+15550100002"),
        ("Nani", "+15550100003"), ("Nana", "+15550100004"),
        ("Auntie", "+15550100005"), ("Uncle", "+15550100006"),
        ("Mama", "+15550100007"), ("Papa", "+15550100008")]
PAGE = Path(__file__).with_name("sim.html")


class FakeRelatives:
    """Stands in for WhatsApp."""

    def __init__(self, folder):
        self.folder, self.offline = folder, False
        self._waiting, self._lock = [], threading.Lock()

    def send_voice(self, to, ogg, seconds, waveform):
        if self.offline:
            raise Offline
        time.sleep(0.3)
        return uuid.uuid4().hex

    def find_sent(self, to, ogg, since):
        if self.offline:
            raise Offline
        return None

    def fetch(self):
        if self.offline:
            raise Offline
        with self._lock:
            return list(self._waiting)

    def ack(self, incoming):
        with self._lock:
            self._waiting.remove(incoming)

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
            self._waiting.append(Incoming(wa_id, (phone,), ogg, time.time()))


class Box:
    def __init__(self, data: Path, silent=False, cfg=None):
        for name in ("recordings", "outgoing", "incoming"):
            (data / name).mkdir(parents=True, exist_ok=True)
        self.cfg = cfg or Config(quiet_enabled=False)
        self.store = Store(data / "box.db")
        if not self.store.people():
            for slot, (name, phone) in enumerate(DEMO):
                self.store.add_person(name, slot, phone)
        self.audio = SilentAudio(time.monotonic) if silent else DeviceAudio(self.cfg)
        if silent:
            self.audio.mic = _tones((300, 3.0))   # pretend he talks for 3 seconds
        self.relatives = FakeRelatives(data / "incoming")
        self.controller = Controller(self.store, self.audio, self.cfg, data / "recordings",
                                     time.time, time.monotonic)
        self.mailman = Mailman(self.store, self.relatives, data / "outgoing", retry_s=2)
        self.events, self._stop = queue.SimpleQueue(), threading.Event()
        self.view = {"state": "idle", "lights": {}}

    def run(self):
        self.mailman.start()
        while not self._stop.is_set():
            try:
                while True:
                    kind, slot = self.events.get_nowait()
                    getattr(self.controller, kind)(slot)
            except queue.Empty:
                pass
            self.controller.tick()
            person = self.controller.person
            self.view = {"state": self.controller.state.value,
                         "person": person["name"] if person else None,
                         "lights": self.controller.lights()}
            time.sleep(0.02)
        self.mailman.stop()

    def stop(self):
        self._stop.set()

    def snapshot(self):
        return {**self.view, "offline": self.relatives.offline,
                "quiet": self.cfg.quiet_enabled and self.cfg.is_quiet(time.time()),
                "people": [{"slot": p["slot"], "name": p["name"]} for p in self.store.people()],
                "waiting": self.store.unplayed_counts(),
                "sent": [{"id": r["id"], "to": r["name"], "status": r["status"],
                          "at": r["created_at"]} for r in self.store.outbox()]}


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

        def do_GET(self):
            if self.path == "/":
                self.reply(PAGE.read_bytes(), "text/html; charset=utf-8")
            elif self.path == "/state":
                self.reply(box.snapshot())
            elif self.path.startswith("/sent/") and self.path[6:].isdigit():
                ogg = box.mailman.ogg_dir / f"{int(self.path[6:])}.ogg"
                if ogg.exists():
                    self.reply(ogg.read_bytes(), "audio/ogg")
                else:
                    self.reply({"error": "not found"}, code=404)
            else:
                self.reply({"error": "not found"}, code=404)

        def do_POST(self):
            # Requiring JSON stops other websites from pressing buttons here.
            if self.headers.get("Content-Type") != "application/json":
                return self.reply({"error": "json only"}, code=415)
            try:
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
                if self.path in ("/press", "/release"):
                    box.events.put((self.path[1:], int(body["slot"])))
                elif self.path == "/says":
                    person = box.store.person_at(int(body["slot"]))
                    box.relatives.says(person["phone"], str(body["text"])[:500])
                elif self.path == "/offline":
                    box.relatives.offline = bool(body["on"])
                else:
                    return self.reply({"error": "not found"}, code=404)
            except Exception as e:
                return self.reply({"error": repr(e)}, code=400)
            self.reply({"ok": True})

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def main():
    ap = argparse.ArgumentParser(description="Kabootar simulator")
    ap.add_argument("--silent", action="store_true", help="no speaker, and a 3-second hum instead of the mic")
    ap.add_argument("--port", type=int, default=8737)
    ap.add_argument("--data", type=Path, default=Path("sim-data"))
    args = ap.parse_args()
    box = Box(args.data, args.silent)
    server = make_server(box, args.port)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    print(f"Box running at http://localhost:{args.port}  (Ctrl-C to stop)", flush=True)
    try:
        box.run()
    except KeyboardInterrupt:
        box.mailman.stop()


if __name__ == "__main__":
    main()
