"""Moves messages between the store and the transport, off the button thread."""
import threading
import time

from .audio import make_voice_note
from .transport import NotSent, NotYet, Offline, Rejected, Unsure


class Mailman:
    def __init__(self, store, transport, ogg_dir, log=print, retry_s=5.0, poll_s=1.0,
                 clock=time.time):
        self.store, self.transport, self.ogg_dir = store, transport, ogg_dir
        self.log, self.retry_s, self.poll_s, self.clock = log, retry_s, poll_s, clock
        self.strangers = []     # voice notes from people not on the box, for the settings page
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
            for step in (self.receive, self.send_all, self.tick_heard):
                try:
                    step()
                except Offline:
                    wait = self.retry_s
                except Exception as e:
                    self.log(f"{step.__name__} failed: {e!r}")
                    wait = self.retry_s
            self._stop.wait(wait)

    def receive(self):
        strangers = []
        for msg in self.transport.fetch():
            person = self.store.person_for(msg.sender)
            if person is None:
                # Not acknowledged: if it is a relative under an identity we
                # don't know yet, the message arrives once a parent adds them.
                strangers.append(msg)
                continue
            self.store.learn_identities(person, msg.sender)
            try:
                path = self.transport.collect(msg)
            except NotYet:
                continue
            self.store.add_incoming(msg.wa_id, person["id"], path, msg.sent_at, msg.chat)
            self.transport.ack(msg)
        self.strangers = strangers

    def tick_heard(self):
        for row in self.store.unticked():
            try:
                self.transport.mark_heard(row["chat"], row["wa_id"])
            except Offline:
                raise
            except Exception as e:     # only ticks: not worth trying forever
                self.log(f"could not send blue ticks for message {row['id']}: {e}")
            self.store.set_ticked(row["id"])

    def send_all(self):
        while not self._stop.is_set() and (row := self.store.next_outgoing(self.clock())):
            self._send(row)

    def _send(self, row):
        i, ogg = row["id"], self.ogg_dir / f"{row['id']}.ogg"
        to = row["phone"] or row["lid"]
        if row["status"] == "uncertain":
            self._settle(row, to, ogg)
            return
        if row["slot"] < 0:
            self.store.set_send_status(i, "failed", error="this person was removed")
            return
        # Checked first, so that hours without Wi-Fi do not wear out the SD card.
        if self.transport.status()["state"] != "connected":
            raise Offline
        try:
            seconds, bars = make_voice_note(row["path"], ogg)
        except Exception as e:   # unreadable recording: don't block the ones behind it
            self.store.set_send_status(i, "failed", error=repr(e))
            self.log(f"recording {i} is unreadable: {e!r}")
            return
        self.store.begin_send(i)
        try:
            wa_id = self.transport.send_voice(to, ogg, seconds, bars)
        except Offline:
            self.store.set_send_status(i, "pending")
            raise
        except NotSent as e:
            wait = min(3600, 30 * 2 ** min(row["attempts"], 10))
            self.store.put_off(i, str(e), self.clock() + wait)
            self.log(f"message {i} did not go out, trying again in {wait}s: {e}")
        except Rejected as e:
            self.store.set_send_status(i, "failed", error=str(e))
            self.log(f"message {i} was rejected: {e}")
        except Unsure as e:
            self.store.set_send_status(i, "uncertain", e.wa_id, str(e), self.clock() + 5)
        except Exception as e:
            self.store.set_send_status(i, "uncertain", error=repr(e))
            raise
        else:
            self.store.set_send_status(i, "sent", wa_id)

    def _settle(self, row, to, ogg):
        """Did an unconfirmed message go out? Only send again once we know it did not."""
        try:
            wa_id = self.transport.find_sent(to, ogg, row["created_at"], row["wa_id"])
        except Unsure as e:
            self.store.set_send_status(row["id"], "uncertain", e.wa_id, str(e), self.clock() + 15)
        else:
            self.store.set_send_status(row["id"], "sent" if wa_id else "pending", wa_id)
