"""What each button press does. No hardware, network or threads in here.

A tap listens and a hold talks, whether or not the button is lit.

`press`, `release`, `try_volume` and `tick` must all be called from one thread.

`audio` provides: play(path), chime(name), playing(), stop_playing(), open_mic(),
mic_ready(), close_mic(), start_recording(path), recording() -> RecStatus,
stop_recording(keep) -> bool. `play` raises SpeakerFailed if the message is
fine but could not be heard. Opening a Bluetooth mic can take seconds.
"""
from datetime import datetime
from enum import Enum


HOLD_S = 0.7           # down for less than this is a tap
COO_GAP_S = 30         # replies often come together, and one coo is enough for them all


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
        self._pressed = None      # (person, when) of a press that isn't yet a tap or a hold
        self.held = False         # he is holding the button of the person he is talking to
        self._ends_at = None      # when the message ends, once he has let go
        self._rec_began = 0.0
        self._seen_inbox = store.last_inbox_id()
        self._next_coo = mono()   # until then, a new message only lights its button

    # events. `at` is when it happened, which can be a while ago if the mic was slow to open.
    def press(self, slot, at=None):
        at = self.mono() if at is None else at
        if self.state in TALKING:
            if self.person["slot"] == slot:
                self.held, self._ends_at = True, None   # his hand slipped, so the same message goes on
        elif self._pressed is None and not self.cfg.is_quiet(self.wall()):
            person = self.store.person_at(slot)
            if person:
                self._pressed = person, at

    def release(self, slot, at=None):
        at = self.mono() if at is None else at
        if self._pressed and self._pressed[0]["slot"] == slot:
            (person, began), self._pressed = self._pressed, None
            if at - began < HOLD_S and self.state is State.IDLE:    # mashing can't skip or interrupt
                self._listen(person)
        elif self.held and self.person["slot"] == slot:
            self.held = False
            if self.state is State.RECORDING and self.audio.recording().heard_speech:
                self._ends_at = at + self.cfg.release_wait_s
            else:
                self._give_up()    # at once, or noise made while mashing could still be sent

    def try_volume(self, _slot=None, _at=None):
        """The parents moved the volume slider: lets them hear it, unless he is busy or it is quiet hours."""
        if self.state is State.IDLE and not self._pressed and not self.cfg.is_quiet(self.wall()):
            self.audio.chime("volume")

    def tick(self):
        if self._pressed and self.mono() - self._pressed[1] >= HOLD_S:
            self._talk()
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
    def ending(self):
        """He let go, and the message ends in a moment unless he presses again."""
        return self._ends_at is not None

    # recording
    def _talk(self):
        (person, _), self._pressed = self._pressed, None
        if self.store.sends_since(self.wall() - 3600) >= self.cfg.max_sends_per_hour:
            self.log("hourly limit reached")
            if self.state is State.IDLE:
                self.audio.chime("no")
            return
        if self.state is State.PLAYING:
            self.audio.stop_playing()    # a new message cut off here stays new, with its light on
            self._idle()
        self.person, self.held, self._mic_open = person, True, False
        self.state = State.OPENING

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
        self._give_up()

    def _give_up(self):
        """Ends without a message, however far it got."""
        if self.state is State.RECORDING:
            self._finish_recording()
            return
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
        elif self.ending and self.mono() >= self._ends_at:     # whatever the room sounds like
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
    def _listen(self, person):
        """Plays the new messages, or the last one again if there are none."""
        self.person = person
        if self.store.next_unplayed(person["id"]):
            self._queue_mode = True
            self._play_next()
        elif last := self.store.last_played(person["id"]):
            self._play(last)
        else:
            self.audio.chime("no")
            self._idle()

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
        self._queue_mode = self.held = False
        self._ends_at = None

    def _announce(self):
        if self.audio.playing():   # asked every time, because it also lets go of the speaker
            return
        newest = self.store.last_inbox_id()
        if newest > self._seen_inbox:
            self._seen_inbox = newest
            if (self.mono() >= self._next_coo and not self.cfg.is_quiet(self.wall())
                    and self.store.unplayed_counts()):
                self.audio.chime("new")
                self._next_coo = self.mono() + COO_GAP_S

    def lights(self) -> dict[int, str]:
        """slot -> 'on' or 'pulse'; anything missing is off."""
        out = {}
        if not self.cfg.is_quiet(self.wall()):
            out = {slot: "on" for slot in self.store.unplayed_counts()}
        if self.state in TALKING:
            out[self.person["slot"]] = "pulse"
        return out
