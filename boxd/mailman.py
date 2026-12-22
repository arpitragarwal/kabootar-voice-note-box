"""Moves messages between the store and the transport, off the button thread."""
import threading

from .audio import make_voice_note
from .transport import Offline, Rejected


class Mailman:
    def __init__(self, store, transport, ogg_dir, log=print, retry_s=5.0, poll_s=1.0):
        self.store, self.transport, self.ogg_dir = store, transport, ogg_dir
        self.log, self.retry_s, self.poll_s = log, retry_s, poll_s
        self._stop = threading.Event()
        self._thread = None
        store.recover_interrupted_sends()

    def start(self):
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=10)

    def _run(self):
        while not self._stop.is_set():
            wait = self.poll_s
            for step in (self.receive, self.send_all):
                try:
                    step()
                except Offline:
                    wait = self.retry_s
                except Exception as e:
                    self.log(f"{step.__name__} failed: {e!r}")
                    wait = self.retry_s
            self._stop.wait(wait)

    def receive(self):
        for msg in self.transport.fetch():
            person = self.store.person_for(msg.sender)
            if person is None:
                self.log("ignored a message from someone not approved")
            else:
                self.store.add_incoming(msg.wa_id, person["id"], msg.path, msg.sent_at)
            self.transport.ack(msg)

    def send_all(self):
        while not self._stop.is_set() and (row := self.store.next_outgoing()):
            self._send(row)

    def _send(self, row):
        to = row["phone"] or row["lid"]
        ogg = self.ogg_dir / f"{row['id']}.ogg"
        if row["status"] == "uncertain":
            wa_id = self.transport.find_sent(to, ogg, row["created_at"])
            self.store.set_send_status(row["id"], "sent" if wa_id else "pending", wa_id)
            return
        try:
            seconds, bars = make_voice_note(row["path"], ogg)
        except Exception as e:   # unreadable recording: don't block the ones behind it
            self.store.set_send_status(row["id"], "failed", error=repr(e))
            self.log(f"recording {row['id']} is unreadable: {e!r}")
            return
        self.store.set_send_status(row["id"], "sending")
        try:
            wa_id = self.transport.send_voice(to, ogg, seconds, bars)
        except Offline:
            self.store.set_send_status(row["id"], "pending")
            raise
        except Rejected as e:
            self.store.set_send_status(row["id"], "failed", error=str(e))
            self.log(f"message {row['id']} was rejected: {e}")
        except Exception as e:
            self.store.set_send_status(row["id"], "uncertain", error=repr(e))
            raise
        else:
            self.store.set_send_status(row["id"], "sent", wa_id)
