from datetime import datetime, time as clock

import numpy as np
import pytest
import soundfile as sf

from boxd.audio import RATE, SilentAudio, make_voice_note
from boxd.config import Config
from boxd.controller import COO_GAP_S, HOLD_S, Controller, SpeakerFailed, State
from boxd.mailman import Mailman
from boxd.store import Store
from boxd.transport import Incoming, NotSent, Offline, Rejected, Unsure

NOON = datetime(2026, 12, 21, 12).timestamp()


def voice(secs, level=0.2):
    """Speech-like: noise in syllables with short gaps."""
    t = np.arange(int(secs * RATE)) / RATE
    noise = np.random.default_rng(1).normal(0, level, len(t))
    return (noise * ((t % 0.4) < 0.28)).astype(np.float32)


def hush(secs, level=0.0):
    return np.random.default_rng(2).normal(0, level, int(secs * RATE)).astype(np.float32)


class Rig:
    def __init__(self, tmp):
        self.t, self.tmp = 0.0, tmp
        self.cfg = Config()
        self.store = Store(tmp / "box.db")
        self.gran = self.store.add_person("Gran", 0, "+1", "1@lid")
        self.nani = self.store.add_person("Nani", 1, "+2")
        self.audio = SilentAudio(lambda: self.t)
        self.c = Controller(self.store, self.audio, self.cfg, tmp,
                            lambda: NOON + self.t, lambda: self.t, log=lambda *_: None)

    def run(self, secs):
        for _ in range(round(secs / 0.02)):
            self.t += 0.02
            self.c.tick()

    def tap(self, slot):
        self.c.press(slot)
        self.c.release(slot)

    def hold(self, slot, secs=0.0):
        """Holds until it is recording, and then for `secs` more."""
        self.c.press(slot)
        self.run(HOLD_S + 0.5)
        assert self.c.state is State.RECORDING and self.c.person["slot"] == slot
        self.run(secs)

    def mash(self, slot, times=10, down=0.1, gap=0.1):
        for _ in range(times):
            self.c.press(slot)
            self.run(down)
            self.c.release(slot)
            self.run(gap)

    def arrives(self, person, secs=1.0, wa_id=None):
        wa_id = wa_id or f"m{self.store.last_inbox_id()}"
        path = self.tmp / f"{wa_id}.ogg"
        sf.write(str(path), voice(secs), RATE, format="OGG", subtype="OPUS")
        self.store.add_incoming(wa_id, person, path, NOON + self.t)
        return path.name

    def heard(self, person, secs=1.0):
        """One he has listened to already."""
        name = self.arrives(person, secs)
        self.store.mark_played(self.store.last_inbox_id(), NOON + self.t)
        self.c.tick()
        return name

    def queued(self):
        return self.store.outbox()


@pytest.fixture
def rig(tmp_path):
    return Rig(tmp_path)


# recording
@pytest.mark.parametrize("noise", [0.0, 0.2])      # as loud as talking, like a TV nearby
def test_holding_records_until_he_lets_go(rig, noise):
    rig.audio.mic = np.concatenate([hush(8), voice(2), hush(10), voice(2), hush(30, noise)])
    rig.hold(1, 22)                            # long pauses don't end it
    assert rig.c.state is State.RECORDING and rig.c.lights() == {1: "pulse"} and not rig.c.ending
    rig.c.release(1)
    rig.run(0.8)
    assert rig.c.state is State.RECORDING and rig.c.ending
    rig.run(0.3)
    [m] = rig.queued()
    assert rig.c.state is State.IDLE and rig.c.lights() == {} and rig.audio.log == ["go", "sent"]
    assert m["person_id"] == rig.nani and sf.info(m["path"]).duration == pytest.approx(23.2, abs=0.4)


def test_nothing_happens_until_a_press_is_a_hold(rig):
    rig.c.press(0)
    rig.run(HOLD_S - 0.1)
    assert rig.c.state is State.IDLE and rig.audio.log == [] and rig.c.lights() == {}
    rig.run(0.2)
    assert rig.audio.log == ["go"] and rig.c.lights() == {0: "pulse"}


def test_a_slip_of_the_hand_loses_nothing(rig):
    rig.audio.mic = voice(30)
    rig.hold(0, 2.5)
    for held in (2, 0.1, 2):                   # finds the button again each time, once only briefly
        rig.c.release(0)
        rig.run(0.8)
        rig.c.press(0)
        rig.run(held)
    assert rig.c.state is State.RECORDING and rig.queued() == []
    rig.c.release(0)
    rig.run(1.1)
    [m] = rig.queued()
    assert rig.audio.log == ["go", "sent"]
    assert sf.info(m["path"]).duration == pytest.approx(10.3, abs=0.4)


def test_pressing_too_late_after_a_slip_starts_another(rig):
    rig.audio.mic = voice(30)
    for _ in range(2):
        rig.hold(0, 2)
        rig.c.release(0)
        rig.run(1.1)                           # the chime is still playing when he presses again
    assert len(rig.queued()) == 2 and rig.audio.log == ["go", "sent", "go", "sent"]


def test_letting_go_before_talking_sends_nothing(rig):
    rig.audio.mic = np.concatenate([hush(1), voice(30)])
    rig.hold(0, 0.3)
    rig.c.release(0)                           # and he talks only now
    assert rig.c.state is State.IDLE and rig.audio.log == ["go", "no"]
    rig.run(5)
    assert rig.queued() == [] and not list(rig.tmp.glob("*.flac")) and not list(rig.tmp.glob("*.part"))


@pytest.mark.parametrize("held", [HOLD_S + 0.04, HOLD_S + 0.1])
def test_letting_go_before_the_beep_ends_closes_the_mic(rig, held):
    closed = []
    rig.audio.close_mic = lambda: closed.append(1)
    rig.audio.mic = voice(30)
    rig.c.press(0)
    rig.run(held)
    assert rig.c.state is State.STARTING
    rig.c.release(0)
    rig.run(3)
    assert closed and rig.c.state is State.IDLE and rig.queued() == [] and rig.audio.log == ["go", "no"]


def test_holding_in_silence_sends_nothing(rig):
    rig.c.press(0)
    rig.run(20)
    assert rig.c.state is State.RECORDING
    rig.c.release(0)
    rig.run(0.1)
    assert rig.c.state is State.IDLE and rig.queued() == [] and rig.audio.log == ["go", "no"]


@pytest.mark.parametrize("down, gap", [(0.02, 0.02), (0.1, 0.1), (0.4, 0.5), (0.6, 1.2)])
def test_mashing_never_sends(rig, down, gap):
    """However noisy he is, and whether or not there is something to play."""
    rig.audio.mic = voice(60)
    rig.heard(rig.gran)
    for slot in (0, 1):
        rig.mash(slot, 20, down, gap)
    assert rig.queued() == [] and "go" not in rig.audio.log


def test_mashing_after_a_message_starts_no_other(rig):
    rig.audio.mic = voice(60)
    rig.heard(rig.gran)
    rig.hold(0, 3)
    rig.c.release(0)
    rig.run(1.1)
    rig.mash(0, 20)
    rig.run(2)
    assert len(rig.queued()) == 1 and rig.audio.log.count("go") == 1 and rig.c.state is State.IDLE


def test_a_long_press_while_mashing_sends_nothing(rig):
    rig.audio.mic = voice(60)
    rig.mash(0, 5)
    rig.mash(0, 1, down=HOLD_S + 0.1)
    rig.mash(0, 20)
    rig.run(3)
    assert rig.queued() == [] and rig.c.state is State.IDLE


def test_other_button_ignored_while_recording(rig):
    rig.audio.mic = voice(30)
    rig.hold(0, 3)
    rig.tap(1)
    rig.c.press(1)
    rig.run(2)
    rig.c.release(1)
    assert rig.c.state is State.RECORDING and rig.c.person["slot"] == 0 and rig.c.held


def test_two_buttons_at_once_count_as_the_first(rig):
    rig.audio.mic = voice(30)
    rig.c.press(0)
    rig.run(0.1)
    rig.c.press(1)
    rig.run(3)
    assert rig.c.state is State.RECORDING and rig.c.person["slot"] == 0
    rig.c.release(1)
    assert rig.c.held
    rig.c.release(0)
    rig.run(3)
    assert [m["person_id"] for m in rig.queued()] == [rig.gran] and rig.c.state is State.IDLE


def test_stops_at_the_limit(rig):
    """Something may be lying on the button."""
    rig.audio.mic = voice(90)
    rig.hold(0, 61)
    assert rig.c.state is State.IDLE
    rig.run(5)
    assert rig.c.state is State.IDLE           # still down, but that starts nothing
    rig.c.release(0)
    rig.run(5)
    [m] = rig.queued()
    assert sf.info(m["path"]).duration == pytest.approx(60, abs=0.2)


@pytest.mark.parametrize("noise", [0.0, 0.004, 0.015])
def test_saying_nothing_sends_nothing(rig, noise):
    rig.audio.mic = hush(30, noise)
    rig.hold(0, 8)
    rig.c.release(0)
    assert rig.c.state is State.IDLE and rig.queued() == []
    assert not list(rig.tmp.glob("*.flac")) and not list(rig.tmp.glob("*.part"))


def test_knock_is_not_speech(rig):
    rig.audio.mic = np.concatenate([hush(1), np.full(int(RATE * .04), .9, np.float32), hush(9)])
    rig.hold(0, 8)
    rig.c.release(0)
    rig.run(2)
    assert rig.queued() == []


def test_talks_over_background_noise(rig):
    rig.audio.mic = hush(20, 0.01) + np.concatenate([hush(1), voice(3), hush(16)])
    rig.hold(0, 6)
    rig.c.release(0)
    rig.run(2)
    assert len(rig.queued()) == 1


def test_unplugged_mic_cannot_hang_the_box(rig):
    rig.hold(0)
    stuck = rig.audio.recording()
    rig.audio.recording = lambda: stuck
    rig.run(63)
    assert rig.c.state is State.IDLE


def test_missing_mic_returns_to_idle(rig):
    def broken():
        raise OSError("no mic")
    rig.audio.open_mic = broken
    rig.c.press(0)
    rig.run(1)
    assert rig.c.state is State.IDLE and rig.audio.log == ["no"]


def test_the_beep_waits_for_a_slow_mic(rig):
    ready = [False]
    rig.audio.mic_ready = lambda: ready[0]
    rig.audio.mic = voice(3)
    rig.c.press(0)
    rig.run(2)
    assert rig.audio.log == [] and rig.c.lights() == {0: "pulse"}     # but the light already shows
    ready[0] = True
    rig.run(1)
    assert rig.audio.log == ["go"] and rig.c.state is State.RECORDING
    rig.run(4)
    rig.c.release(0)
    rig.run(1.1)
    [m] = rig.queued()
    assert sf.info(m["path"]).duration == pytest.approx(5.9, abs=0.4)


def test_presses_count_from_when_they_happened(rig):
    """The mic took 2 seconds to open, and only then is it seen that he let go."""
    rig.audio.mic = voice(30)
    began = rig.t
    rig.c.press(0, began)
    rig.run(HOLD_S + 0.02)
    rig.t += 2
    rig.c.release(0, began + 1)
    rig.run(1)
    assert rig.c.state is State.IDLE and rig.queued() == []
    a = rig.heard(rig.gran)
    rig.t += 2
    rig.c.press(0, rig.t - 1.5)                # a tap that the box was too busy to see
    rig.c.release(0, rig.t - 1.4)
    assert rig.c.state is State.PLAYING and rig.audio.log[-1] == a


# listening
def test_lit_button_plays_oldest_first_then_goes_out(rig):
    a, b = rig.arrives(rig.gran), rig.arrives(rig.gran)
    rig.run(1)
    assert rig.c.lights() == {0: "on"} and rig.audio.log == ["new"]
    rig.tap(0)
    rig.run(1.5)
    assert rig.c.lights() == {0: "on"}
    rig.run(2.5)
    assert rig.audio.log == ["new", a, "next", b] and rig.c.lights() == {}


def test_the_ding_between_messages(rig):
    a, b, c = (rig.arrives(rig.gran) for _ in range(3))
    rig.tap(0)
    rig.run(1.2)                                        # the first has ended, the ding is on
    assert rig.audio.log == [a, "next"] and rig.c.state is State.PLAYING
    assert rig.store.unplayed_counts() == {0: 2}
    rig.tap(0)                                          # pressing now skips nothing
    rig.tap(1)
    rig.run(5)
    assert rig.audio.log == [a, "next", b, "next", c]   # and none after the last
    assert rig.c.state is State.IDLE and rig.c.lights() == {}


def test_mashing_does_not_skip(rig):
    a = rig.arrives(rig.gran, 3)
    rig.run(1)
    for _ in range(20):
        rig.tap(0)
        rig.tap(1)
        rig.run(0.1)
    assert rig.c.state is State.PLAYING and rig.audio.log == ["new", a]


def test_power_cut_while_playing_keeps_the_message(rig):
    rig.arrives(rig.gran, 3)
    rig.tap(0)
    rig.run(1)
    assert Store(rig.tmp / "box.db").unplayed_counts() == {0: 1}


def test_broken_message_is_skipped(rig):
    bad = rig.tmp / "bad.ogg"
    bad.write_bytes(b"nope")
    rig.store.add_incoming("bad", rig.gran, bad, NOON - 5)
    good = rig.arrives(rig.gran)
    rig.tap(0)
    rig.run(2)
    assert good in rig.audio.log and rig.c.lights() == {}


def test_message_waits_while_the_speaker_is_missing(rig):
    a, play = rig.arrives(rig.gran), rig.audio.play
    def broken(path):
        raise SpeakerFailed("unplugged")
    rig.audio.play = broken
    rig.tap(0)
    rig.run(1)
    assert rig.c.state is State.IDLE and rig.c.lights() == {0: "on"}
    rig.audio.play = play
    rig.tap(0)
    rig.run(2)
    assert a in rig.audio.log and rig.c.lights() == {}


def test_a_tap_replays_the_last_message(rig):
    rig.heard(rig.gran)
    b = rig.heard(rig.gran)
    rig.audio.mic = voice(30)                  # even if the room is noisy
    for _ in range(2):
        rig.audio.log.clear()
        rig.tap(0)
        assert rig.audio.log == [b] and rig.c.state is State.PLAYING and rig.c.lights() == {}
        rig.run(2)
        assert rig.c.state is State.IDLE and rig.queued() == []


def test_a_tap_with_nothing_to_play_says_so(rig):
    rig.heard(rig.gran)
    rig.audio.log.clear()
    rig.tap(1)
    rig.run(2)
    assert rig.audio.log == ["no"] and rig.c.state is State.IDLE


def test_a_hold_records_even_on_a_lit_button(rig):
    a = rig.arrives(rig.gran)
    rig.audio.mic = voice(30)
    rig.hold(0, 2)
    rig.c.release(0)
    rig.run(2)
    assert len(rig.queued()) == 1 and a not in rig.audio.log
    assert rig.c.lights() == {0: "on"}         # she is still waiting to be heard


@pytest.mark.parametrize("slot", [0, 1])
def test_a_hold_interrupts_a_message_and_loses_nothing(rig, slot):
    a = rig.arrives(rig.gran, 10)
    rig.audio.mic = voice(30)
    rig.tap(0)
    rig.run(1)
    rig.hold(slot, 2)
    assert rig.store.unplayed_counts() == {0: 1}
    rig.c.release(slot)
    rig.run(2)
    assert [m["person_id"] for m in rig.queued()] == [(rig.gran, rig.nani)[slot]]
    rig.tap(0)
    assert rig.audio.log[-1] == a
    rig.run(11)
    assert rig.c.lights() == {} and rig.c.state is State.IDLE


def test_a_hold_that_began_as_a_message_ended_still_counts(rig):
    rig.arrives(rig.gran)
    rig.tap(0)
    rig.run(0.8)
    rig.hold(0)


def test_no_chime_during_a_recording(rig):
    rig.audio.mic = voice(4)
    rig.hold(0, 1)
    rig.arrives(rig.nani)
    rig.run(2)
    assert "new" not in rig.audio.log
    rig.c.release(0)
    rig.run(2)
    assert rig.audio.log == ["go", "sent"]     # not until the pigeon has flown off
    rig.run(2)
    assert rig.audio.log == ["go", "sent", "new"]


def test_messages_that_come_together_coo_once(rig):
    rig.arrives(rig.gran)
    rig.run(5)
    rig.arrives(rig.nani)
    rig.run(COO_GAP_S - 6)
    assert rig.audio.log == ["new"] and rig.c.lights() == {0: "on", 1: "on"}
    rig.run(10)
    assert rig.audio.log == ["new"]            # nor late, with nothing new to tell him
    rig.arrives(rig.nani)
    rig.run(1)
    assert rig.audio.log == ["new", "new"]


def test_a_tap_does_not_wait_for_the_pigeon(rig):
    a = rig.arrives(rig.gran)
    rig.run(0.5)
    assert rig.audio.log == ["new"] and rig.audio.playing()
    rig.tap(0)
    assert rig.audio.log == ["new", a] and rig.c.state is State.PLAYING


# limits
def test_quiet_hours(rig):
    rig.cfg.quiet_start, rig.cfg.quiet_end = clock(11), clock(13)
    rig.arrives(rig.gran)
    rig.tap(0)
    rig.c.press(0)
    rig.run(2)
    rig.c.release(0)
    assert rig.audio.log == [] and rig.c.lights() == {} and rig.c.state is State.IDLE
    rig.t += 3600
    assert rig.c.lights() == {0: "on"}


def test_the_volume_sound_never_gets_in_his_way(rig):
    rig.c.try_volume()
    assert rig.audio.log == ["volume"]
    rig.run(1)
    rig.audio.log.clear()
    rig.arrives(rig.gran, 2.0)
    rig.tap(0)
    rig.c.try_volume()                       # while a message plays
    assert "volume" not in rig.audio.log
    rig.run(3)
    rig.c.press(0)
    rig.c.try_volume()                       # while he is pressing
    rig.run(HOLD_S + 0.5)
    rig.c.try_volume()                       # and while he talks
    rig.c.release(0)
    rig.run(3)
    rig.cfg.quiet_start, rig.cfg.quiet_end = clock(11), clock(13)
    rig.c.try_volume()
    assert "volume" not in rig.audio.log


def test_quiet_hours_span_midnight():
    cfg = Config(quiet_start=clock(19, 30), quiet_end=clock(6, 30))
    at = lambda h: cfg.is_quiet(datetime(2026, 12, 21, h).timestamp())
    assert at(23) and at(3) and not at(12)


def test_hourly_limit(rig):
    rig.cfg.max_sends_per_hour = 2
    for _ in range(2):
        rig.store.queue_send(rig.gran, "x", NOON)
    rig.c.press(0)
    rig.run(1)
    rig.c.release(0)
    assert rig.audio.log == ["no"] and rig.c.state is State.IDLE
    a = rig.heard(rig.gran, 3)
    rig.tap(0)                                 # he can still listen
    rig.run(0.5)
    rig.c.press(0)                             # and a hold doesn't cut that off for nothing
    rig.run(1)
    assert rig.audio.log[-1] == a and rig.c.state is State.PLAYING


def test_unassigned_button_does_nothing(rig):
    rig.tap(5)
    rig.c.press(5)
    rig.run(2)
    assert rig.c.state is State.IDLE and rig.audio.log == []


# delivery
class Wire:
    def __init__(self):
        self.sent, self.inbox, self.acked, self.heard = [], [], [], []
        self.error = self.found = None
        self.state = "connected"

    def status(self):
        return {"state": self.state}

    def send_voice(self, to, ogg, seconds, waveform):
        if self.error:
            raise self.error
        self.sent.append((to, seconds, len(waveform)))
        return f"id{len(self.sent)}"

    def find_sent(self, *_):
        if isinstance(self.found, Exception):
            raise self.found
        return self.found

    def collect(self, m):
        return f"{m.wa_id}.ogg"

    def mark_heard(self, chat, wa_id):
        if self.error:
            raise self.error
        self.heard.append((chat, wa_id))

    def fetch(self):
        return list(self.inbox)

    def ack(self, m):
        self.acked.append(m.wa_id)


@pytest.fixture
def post(rig):
    rig.wire = Wire()
    rig.mail = Mailman(rig.store, rig.wire, rig.tmp, log=lambda *_: None,
                       clock=lambda: NOON + rig.t)
    rig.flac = rig.tmp / "a.flac"
    sf.write(str(rig.flac), voice(3), RATE)
    return rig


def status(rig):
    return [r["status"] for r in reversed(rig.queued())]


def test_waits_offline_then_sends_once(post):
    post.store.queue_send(post.nani, post.flac, NOON)
    post.wire.error = Offline()
    with pytest.raises(Offline):
        post.mail.send_all()
    assert status(post) == ["pending"]
    post.wire.error = None
    post.mail.send_all()
    post.mail.send_all()
    assert post.wire.sent == [("+2", 3, 64)] and status(post) == ["sent"]


def test_a_long_time_offline_costs_nothing(post):
    post.store.queue_send(post.nani, post.flac, NOON)
    before = sorted(post.tmp.iterdir())
    for state, error in (("offline", None), ("connected", Offline())):   # known, then found out
        post.wire.state, post.wire.error = state, error
        for _ in range(50):
            with pytest.raises(Offline):
                post.mail.send_all()
        if state == "offline":
            assert sorted(post.tmp.iterdir()) == before                  # no file written each time
    post.wire.error = NotSent("hiccup")
    post.mail.send_all()
    post.wire.error = None
    post.t += 29
    post.mail.send_all()
    assert not post.wire.sent
    post.t += 2                     # the first real failure waits 30 seconds, not an hour
    post.mail.send_all()
    assert status(post) == ["sent"]


@pytest.mark.parametrize("found,sends", [("abc", 0), (None, 1)])
def test_uncertain_send_is_checked_before_repeating(post, found, sends):
    post.store.queue_send(post.gran, post.flac, NOON)
    post.wire.error = TimeoutError()
    with pytest.raises(TimeoutError):
        post.mail.send_all()
    assert status(post) == ["uncertain"]
    post.wire.error, post.wire.found = None, found
    post.mail.send_all()
    assert len(post.wire.sent) == sends and status(post) == ["sent"]


def test_crash_mid_send_becomes_uncertain(post):
    i = post.store.queue_send(post.gran, post.flac, NOON)
    post.store.set_send_status(i, "sending")
    Mailman(post.store, post.wire, post.tmp)
    assert status(post) == ["uncertain"]


def test_bad_recording_or_rejection_does_not_block_others(post):
    post.store.queue_send(post.gran, post.tmp / "gone.flac", NOON)
    post.store.queue_send(post.gran, post.flac, NOON)
    post.mail.send_all()
    assert status(post) == ["failed", "sent"]
    post.store.queue_send(post.gran, post.flac, NOON)
    post.wire.error = Rejected("no")
    post.mail.send_all()
    assert status(post)[-1] == "failed"


def test_only_approved_people_and_no_duplicates(post):
    m = lambda i, *who: Incoming("chat", i, who, NOON)
    post.wire.inbox = [m("1", "+1"), m("1", "+1"), m("2", "1@lid"), m("3", "+999")]
    post.mail.receive()
    assert post.store.unplayed_counts() == {0: 2} and post.wire.acked == ["1", "1", "2"]
    assert [s.sender for s in post.mail.strangers] == [("+999",)]


def test_waiting_messages_do_not_block_others(post):
    for person in (post.gran, post.nani):
        post.store.queue_send(person, post.flac, NOON)
    post.wire.error = NotSent("busy")
    post.mail._send(post.store.next_outgoing(NOON))
    post.wire.error = None
    post.mail.send_all()
    assert status(post) == ["pending", "sent"]
    post.t += 31
    post.mail.send_all()
    assert status(post) == ["sent", "sent"]


def test_unsure_stays_unsure_until_settled(post):
    post.store.queue_send(post.gran, post.flac, NOON)
    post.wire.error, post.wire.found = Unsure("w1"), Unsure("w1")
    for _ in range(5):
        post.mail.send_all()
        post.t += 20
    assert status(post) == ["uncertain"] and post.store.outbox()[0]["wa_id"] == "w1"
    post.wire.error, post.wire.found = None, "w1"
    post.mail.send_all()
    assert status(post) == ["sent"] and post.wire.sent == []


def test_blue_ticks_wait_for_him_to_listen(post):
    post.wire.inbox = [Incoming("chat", "1", ("+1",), NOON)]
    post.mail.receive()
    post.mail.tick_heard()
    assert post.wire.heard == []
    post.store.mark_played(1, NOON)
    post.wire.error = Offline()
    with pytest.raises(Offline):
        post.mail.tick_heard()
    post.wire.error = None
    post.mail.tick_heard()
    post.mail.tick_heard()
    assert post.wire.heard == [("chat", "1")]


def test_removed_person(post):
    post.arrives(post.gran)
    post.store.queue_send(post.gran, post.flac, NOON)
    post.store.remove_person(post.gran)
    post.mail.send_all()
    assert status(post) == ["failed"] and post.wire.sent == []
    assert post.store.unplayed_counts() == {} and post.store.person_for(["+1"]) is None
    assert post.store.add_person("Granny", 3, "+1", "1@lid") == post.gran
    assert post.store.unplayed_counts() == {3: 1}


def test_opens_a_box_from_the_first_version(tmp_path):
    import sqlite3
    from boxd.store import SCHEMA
    db = sqlite3.connect(tmp_path / "old.db")
    db.executescript(SCHEMA)
    db.execute("INSERT INTO people VALUES (1, 'Gran', 0, '+1', NULL)")
    db.execute("INSERT INTO inbox (wa_id, person_id, path, sent_at) VALUES ('m', 1, 'x', 5)")
    db.commit()
    db.close()
    for _ in range(2):
        store = Store(tmp_path / "old.db")
        assert store.unplayed_counts() == {0: 1} and store.next_outgoing(0) is None
        store.close()


def test_settings_are_checked_together():
    cfg = Config()
    with pytest.raises(ValueError):
        cfg.update({"volume": 0.5, "quiet_start": "25:00"})
    for bad in ({"volume": 9}, {"volume": True}, {"nonsense": 1}, {"quiet_enabled": "yes"}):
        with pytest.raises(ValueError):
            cfg.update(bad)
    assert cfg == Config()
    cfg.update({"volume": 0.5, "quiet_start": "20:15"})
    again = Config()
    again.update(cfg.as_dict())
    assert again == cfg and again.quiet_start == clock(20, 15)


def test_settings_saved_by_an_older_version_still_load(tmp_path):
    from boxd.box import Box
    store = Store(tmp_path / "box.db")
    store.save_setting("config", {"volume": 0.4, "tap_silence_s": 3.0, "no_speech_s": 9.0})
    store.close()
    cfg = Box(tmp_path, None, lambda cfg: SilentAudio(lambda: 0.0)).cfg
    assert (cfg.volume, cfg.release_wait_s) == (0.4, 1.0)


def test_voice_note_format(tmp_path):
    sf.write(str(tmp_path / "a.flac"), voice(2.4), RATE)
    secs, bars = make_voice_note(tmp_path / "a.flac", tmp_path / "a.ogg")
    info = sf.info(str(tmp_path / "a.ogg"))
    assert (info.format, info.subtype, info.channels) == ("OGG", "OPUS", 1)
    assert secs == 2 and len(bars) == 64 and max(bars) == 100 and min(bars) >= 0


@pytest.mark.parametrize("room", [0.0, 0.004])
def test_silence_at_the_end_is_not_sent(tmp_path, room):
    src, ogg = tmp_path / "a.flac", tmp_path / "a.ogg"
    sound = np.concatenate([hush(1), voice(2), hush(3), voice(2), hush(5)])         # the pause stays
    sf.write(str(src), sound + hush(13, room), RATE)
    secs, _ = make_voice_note(src, ogg)
    assert sf.info(str(ogg)).duration == pytest.approx(8.9, abs=0.15) and secs == 9
    assert sf.info(str(src)).duration == 13        # the original is kept whole


@pytest.mark.parametrize("quiet", [0, 5])
@pytest.mark.parametrize("loud, soft", [(0.2, 0.01), (0.05, 0.004), (0.01, 0.004)])     # the last: a quiet mic
def test_soft_talking_at_the_end_is_sent(tmp_path, loud, soft, quiet):
    said = np.concatenate([voice(3, loud), voice(3, soft)])
    sound = np.concatenate([said, hush(quiet)])
    sf.write(str(tmp_path / "a.flac"), sound + hush(len(sound) / RATE, 0.0005), RATE)
    make_voice_note(tmp_path / "a.flac", tmp_path / "a.ogg")
    assert 5.85 < sf.info(str(tmp_path / "a.ogg")).duration < 7.2


@pytest.mark.parametrize("end", [0, 0.5])
def test_a_short_silence_at_the_end_is_left_alone(tmp_path, end):
    sf.write(str(tmp_path / "a.flac"), np.concatenate([voice(2.2), hush(end)]), RATE)
    make_voice_note(tmp_path / "a.flac", tmp_path / "a.ogg")
    assert sf.info(str(tmp_path / "a.ogg")).duration == pytest.approx(2.2 + end, abs=0.03)


def test_a_recording_with_no_clear_talking_is_not_trimmed(tmp_path):
    sf.write(str(tmp_path / "a.flac"), hush(4, 0.004), RATE)
    make_voice_note(tmp_path / "a.flac", tmp_path / "a.ogg")
    assert sf.info(str(tmp_path / "a.ogg")).duration == pytest.approx(4, abs=0.03)
