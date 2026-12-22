"""The whole box: buttons in, sound out, messages both ways."""
import queue
import threading
import time
from pathlib import Path

from .config import Config
from .controller import Controller
from .mailman import Mailman
from .store import Store


class Box:
    def __init__(self, data: Path, transport, make_audio, people=(), quiet=True, log=print):
        for name in ("recordings", "outgoing"):
            (data / name).mkdir(parents=True, exist_ok=True)
        data.chmod(0o700)
        self.data, self.transport = data, transport
        self.store = Store(data / "box.db")
        self.cfg = Config(quiet_enabled=quiet)
        self.cfg.update(self.store.setting("config", {}))
        if not self.store.people():
            for slot, (name, phone) in enumerate(people):
                self.store.add_person(name, slot, phone)
        self.audio = make_audio(self.cfg)
        self.controller = Controller(self.store, self.audio, self.cfg, data / "recordings",
                                     time.time, time.monotonic, log=log)
        self.mailman = Mailman(self.store, transport, data / "outgoing", log=log, retry_s=2)
        self.events, self._stop = queue.SimpleQueue(), threading.Event()
        self.view = {"state": "idle", "lights": {}}

    def configure(self, changes):
        self.cfg.update(changes)
        self.store.save_setting("config", self.cfg.as_dict())

    def run(self, beat=lambda: None):
        """Calls `beat` all the while, to show that it is not stuck."""
        self.transport.start()
        self.mailman.start()
        try:
            while not self._stop.is_set():
                beat()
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
        finally:
            self.mailman.stop()
            self.transport.stop()

    def stop(self):
        self._stop.set()
