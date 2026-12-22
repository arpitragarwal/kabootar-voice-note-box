"""What each button press does. No hardware, network or threads in here.

`press`, `release` and `tick` must all be called from one thread.

`audio` provides: play(path), chime(name), playing(), start_recording(path),
recording() -> RecStatus, stop_recording(keep) -> bool. `play` raises
SpeakerFailed if the message is fine but could not be heard.
"""
from datetime import datetime
from enum import Enum


class SpeakerFailed(Exception):
    pass


class State(str, Enum):
    IDLE = "idle"
    STARTING = "starting"    # the "go ahead" beep
    RECORDING = "recording"
    PLAYING = "playing"


class Controller:
    def __init__(self, store, audio, cfg, rec_dir, wall, mono, log=print):
        self.store, self.audio, self.cfg = store, audio, cfg
        self.rec_dir, self.wall, self.mono, self.log = rec_dir, wall, mono, log
        self.state = State.IDLE
        self.person = None        # who the current action is about
        self._queue_mode = False  # playing new messages, as opposed to a replay
        self._current = None      # inbox row being played; none during the ding between two
        self._held_since = None   # set while the button that began this is still down
        self._path = None
        self._rec_began = 0.0
        self._seen_inbox = store.last_inbox_id()

    # events
    def press(self, slot):
        if self.state is State.RECORDING and self.person["slot"] == slot:
            self._finish_recording()
            return
        if self.state is not State.IDLE:
            return                 # mashing can't skip or interrupt
        person = self.store.person_at(slot)
        if person is None or self.cfg.is_quiet(self.wall()):
            return
        self.person = person
        if self.store.next_unplayed(person["id"]):
            self._queue_mode = True
            self._play_next()
        elif self.store.sends_since(self.wall() - 3600) >= self.cfg.max_sends_per_hour:
            self.log("hourly limit reached")
            self.audio.chime("no")
            self._idle()
        else:
            self._held_since = self.mono()
            self.audio.chime("go")
            self.state = State.STARTING

    def release(self, slot):
        if self.person and self.person["slot"] == slot:
            self._held_since = None

    def tick(self):
        if self.state is State.STARTING and not self.audio.playing():
            self._start_recording()
        elif self.state is State.RECORDING:
            self._check_recording()
        elif self.state is State.PLAYING and not self.audio.playing():
            self._played()
        if self.state is State.IDLE:
            self._announce()

    # recording
    def _start_recording(self):
        stamp = datetime.fromtimestamp(self.wall()).strftime("%Y-%m-%d_%H%M%S_%f")
        self._path = self.rec_dir / f"{stamp}_to-{self.person['id']}.flac"
        try:
            self.audio.start_recording(self._path)
        except Exception as e:
            self.log(f"microphone failed: {e}")
            self.audio.chime("no")
            self._idle()
            return
        self._rec_began = self.mono()
        self.state = State.RECORDING

    def _check_recording(self):
        rec, cfg = self.audio.recording(), self.cfg
        if (self._held_since is not None and not rec.heard_speech
                and self.mono() - self._held_since >= cfg.hold_replay_s):
            last = self.store.last_played(self.person["id"])
            if last:
                self.audio.stop_recording(keep=False)
                self._queue_mode = False
                self._play(last)
                return
            self._held_since = None
        # The second test covers an unplugged mic, where sound stops arriving.
        if (rec.elapsed >= cfg.max_record_s
                or self.mono() - self._rec_began >= cfg.max_record_s + 2):
            self._finish_recording()
        elif rec.heard_speech and rec.silence >= cfg.end_silence_s:
            self._finish_recording()
        elif not rec.heard_speech and rec.elapsed >= cfg.no_speech_s:
            self._finish_recording()

    def _finish_recording(self):
        keep = self.audio.recording().heard_speech
        try:
            saved = self.audio.stop_recording(keep=keep)
        except Exception as e:
            self.log(f"could not save recording: {e}")
            saved = False
        if saved:
            self.store.queue_send(self.person["id"], self._path, self.wall())
            self.audio.chime("sent")
        else:
            self.audio.chime("no")
        self._idle()

    # playing
    def _play_next(self):
        row = self.store.next_unplayed(self.person["id"])
        self._play(row) if row else self._idle()

    def _play(self, row):
        self._current = row
        try:
            self.audio.play(row["path"])
            self.state = State.PLAYING
        except SpeakerFailed as e:
            self.log(f"speaker failed: {e}")     # the message stays waiting, with its light on
            self._idle()
        except Exception as e:
            self.log(f"cannot play message {row['id']}: {e}")
            if self._queue_mode:
                self.store.mark_unplayable(row["id"])  # or its light never goes out
                self._play_next()
            else:
                self._idle()

    def _played(self):
        if not self._queue_mode:
            self._idle()
            return
        if self._current:
            self.store.mark_played(self._current["id"], self.wall())
            self._current = None
            if self.store.next_unplayed(self.person["id"]):
                self.audio.chime("next")    # when it ends, we come back here
                return
        self._play_next()

    def _idle(self):
        self.state = State.IDLE
        self.person = self._current = self._held_since = self._path = None
        self._queue_mode = False

    def _announce(self):
        newest = self.store.last_inbox_id()
        if newest > self._seen_inbox and not self.audio.playing():
            self._seen_inbox = newest
            if not self.cfg.is_quiet(self.wall()) and self.store.unplayed_counts():
                self.audio.chime("new")

    def lights(self) -> dict[int, str]:
        """slot -> 'on' or 'pulse'; anything missing is off."""
        out = {}
        if not self.cfg.is_quiet(self.wall()):
            out = {slot: "on" for slot in self.store.unplayed_counts()}
        if self.state in (State.STARTING, State.RECORDING):
            out[self.person["slot"]] = "pulse"
        return out
