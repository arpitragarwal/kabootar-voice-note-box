"""What each button press does. No hardware, network or threads in here.

`press`, `release` and `tick` must all be called from one thread.

`audio` provides: play(path), chime(name), playing(), open_mic(), mic_ready(),
close_mic(), start_recording(path), recording() -> RecStatus,
stop_recording(keep) -> bool. `play` raises SpeakerFailed if the message is
fine but could not be heard. Opening a Bluetooth mic can take seconds.
"""
from datetime import datetime
from enum import Enum


HOLD_S = 0.7           # down for less than this is a tap
DOUBLE_TAP_S = 0.6     # longest gap between two quick taps, and between presses when he mashes


class SpeakerFailed(Exception):
    pass


class State(str, Enum):
    IDLE = "idle"
    OPENING = "opening"      # getting the mic ready
    STARTING = "starting"    # the "go ahead" beep
    RECORDING = "recording"
    PLAYING = "playing"


TALKING = (State.OPENING, State.STARTING, State.RECORDING)


class Controller:
    def __init__(self, store, audio, cfg, rec_dir, wall, mono, log=print):
        self.store, self.audio, self.cfg = store, audio, cfg
        self.rec_dir, self.wall, self.mono, self.log = rec_dir, wall, mono, log
        self.state = State.IDLE
        self.person = None        # who the current action is about
        self._queue_mode = False  # playing new messages, as opposed to a replay
        self._current = None      # inbox row being played; none during the ding between two
        self._path = None
        self._forget_presses()
        self._ended = None        # (slot, when) a press ended a message, until he leaves that button alone
        self._rec_began = 0.0
        self._seen_inbox = store.last_inbox_id()

    # events. `at` is when it happened, which can be a while ago if the mic was slow to open.
    def press(self, slot, at=None):
        at = self.mono() if at is None else at
        if self.state in TALKING and self.person["slot"] == slot:
            self._mashed = self._up_at is not None and at - self._up_at <= DOUBLE_TAP_S
            # Only the second press can make a double tap, so that mashing
            # later on never throws away what he has said.
            self._second = self._mashed and self._tapped_at is not None
            self._down_at, self._tapped_at, self._first = at, None, False
            self._ends_at = None   # his hand slipped, so the same message goes on
            return
        if self.state is not State.IDLE:
            return                 # mashing can't skip or interrupt
        if self._ended and self._ended[0] == slot and at - self._ended[1] <= DOUBLE_TAP_S:
            self._ended = slot, at
            return                 # still mashing, so this is not a new message
        self._ended = None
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
            self._down_at, self._mic_open = at, False
            self.state = State.OPENING

    def release(self, slot, at=None):
        at = self.mono() if at is None else at
        if self._ended and self._ended[0] == slot:
            self._ended = slot, at
        if self._down_at is None or self.person["slot"] != slot:
            return
        tap = at - self._down_at < HOLD_S
        self._down_at, self._up_at = None, at
        if tap and self._second:
            self._replay()
            return
        self._tapped_at = at if tap and self._first else None
        if self.state is not State.RECORDING or not self.audio.recording().heard_speech:
            return                 # nothing to send yet, so keep listening
        if self._held_to_talk or not tap:
            self._held_to_talk, self._ends_at = True, at + self.cfg.release_wait_s
        elif not self._first and not self._mashed:
            self._finish_recording()
            self._ended = slot, at

    def tick(self):
        if self.state is State.OPENING:
            self._open_mic()
        elif self.state is State.STARTING and not self.audio.playing():
            self._start_recording()
        elif self.state is State.RECORDING:
            self._check_recording()
        elif self.state is State.PLAYING and not self.audio.playing():
            self._played()
        if self.state is State.IDLE:
            self._announce()

    @property
    def held(self):
        return self._down_at is not None

    @property
    def ending(self):
        """He let go, and the message ends in a moment unless he presses again."""
        return self._ends_at is not None

    # recording
    def _open_mic(self):
        """The beep means "talk now", so it waits until the mic can hear him."""
        if not self._mic_open:
            try:
                self.audio.open_mic()
                self._mic_open = True
            except Exception as e:
                self._mic_failed(e)
        elif self.audio.mic_ready():
            self.audio.chime("go")
            self.state = State.STARTING

    def _mic_failed(self, e):
        self.log(f"microphone failed: {e}")
        self.audio.close_mic()
        self.audio.chime("no")
        self._idle()

    def _start_recording(self):
        stamp = datetime.fromtimestamp(self.wall()).strftime("%Y-%m-%d_%H%M%S_%f")
        self._path = self.rec_dir / f"{stamp}_to-{self.person['id']}.flac"
        try:
            self.audio.start_recording(self._path)
        except Exception as e:
            self._mic_failed(e)
            return
        self._rec_began = self.mono()
        self.state = State.RECORDING

    def _check_recording(self):
        rec, cfg = self.audio.recording(), self.cfg
        # The second test covers an unplugged mic, where sound stops arriving.
        if (rec.elapsed >= cfg.max_record_s
                or self.mono() - self._rec_began >= cfg.max_record_s + 2):
            self._finish_recording()
        elif self.held:
            pass                   # never cut him off while he holds the button
        elif self.ending:
            if self.mono() >= self._ends_at:     # whatever the room sounds like
                self._finish_recording()
        elif rec.heard_speech and rec.silence >= cfg.tap_silence_s:
            self._finish_recording()             # he tapped, and forgot to press again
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
    def _replay(self):
        last = self.store.last_played(self.person["id"])
        if not last:
            return                 # nothing to replay, so keep recording
        if self.state is State.RECORDING:
            self.audio.stop_recording(keep=False)
        else:
            self.audio.close_mic()
        self._forget_presses()
        self._play(last)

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
        self.person = self._current = self._path = None
        self._queue_mode = False
        self._forget_presses()

    def _forget_presses(self):
        self._down_at = None        # when the button went down, while it still is
        self._up_at = None          # when it last came up
        self._first = True          # no press since the one that began this
        self._tapped_at = None      # when that one ended, if it was a tap
        self._mashed = False        # this press came right after the last one
        self._second = False        # the same, and the last one was that first tap
        self._held_to_talk = False  # he talked while holding, then let go
        self._ends_at = None        # when the message ends, once he has let go

    def _announce(self):
        if self.audio.playing():   # asked every time, because it also lets go of the speaker
            return
        newest = self.store.last_inbox_id()
        if newest > self._seen_inbox:
            self._seen_inbox = newest
            if not self.cfg.is_quiet(self.wall()) and self.store.unplayed_counts():
                self.audio.chime("new")

    def lights(self) -> dict[int, str]:
        """slot -> 'on' or 'pulse'; anything missing is off."""
        out = {}
        if not self.cfg.is_quiet(self.wall()):
            out = {slot: "on" for slot in self.store.unplayed_counts()}
        if self.state in TALKING:
            out[self.person["slot"]] = "pulse"
        return out
