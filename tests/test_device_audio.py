"""The real-device code, against a stand-in for the sound library."""
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
import soundfile as sf

from boxd import audio as audio_module
from boxd.audio import CHIMES, RATE, DeviceAudio, find_device, resample, volume_gain
from boxd.config import Config
from boxd.controller import SpeakerFailed


@pytest.fixture
def sd(monkeypatch):
    fake = SimpleNamespace(stream=SimpleNamespace(active=True), played=None, mic=None)

    class InputStream:
        def __init__(self, callback, device=None, **_):
            self.callback, self.open, self.device = callback, True, device
            fake.mic = self

        def start(self): pass
        def stop(self): pass
        def close(self): self.open = False

    fake.InputStream = InputStream
    fake.play = lambda data, rate, device=None: setattr(fake, "played", (data, rate, device))
    # Like the real library: a device plugged in later is unseen until it starts again.
    fake.plugged_in, fake.seen = [], []
    fake.query_devices = lambda: fake.seen
    fake.stop = lambda: setattr(fake.stream, "active", False)
    fake._terminate = lambda: None
    fake._initialize = lambda: setattr(fake, "seen", list(fake.plugged_in))
    fake.get_stream = lambda: fake.stream
    monkeypatch.setitem(sys.modules, "sounddevice", fake)
    return fake


def test_the_mic_is_ready_once_it_sends_real_sound(sd, tmp_path, monkeypatch):
    now = [0.0]
    monkeypatch.setattr("boxd.audio.time.monotonic", lambda: now[0])
    audio, path = DeviceAudio(Config()), tmp_path / "a.flac"
    audio.open_mic()
    send = lambda level: sd.mic.callback(np.full((480, 1), level, np.float32), 480, None, None)
    assert not audio.mic_ready()
    send(0)                                              # Bluetooth, still switching
    assert not audio.mic_ready()
    send(0.001)
    assert audio.mic_ready()
    send(0.5)                                            # the beep, which must not be in the recording
    mic = sd.mic
    audio.start_recording(path)
    assert sd.mic is mic                                 # not opened twice
    send(0.1)
    audio.stop_recording(True)
    data = sf.read(str(path))[0]
    assert len(data) == 480 and data.max() < 0.11 and not mic.open
    audio.open_mic()
    now[0] = 4                                           # a mic that stays silent cannot block him for ever
    assert audio.mic_ready()
    audio.close_mic()
    assert not sd.mic.open


@pytest.mark.parametrize("boost, heard", [(1, False), (8, True)])
def test_a_quiet_mic_can_be_boosted(sd, tmp_path, boost, heard):
    audio, path = DeviceAudio(Config(), boost=boost), tmp_path / "a.flac"
    audio.start_recording(path)
    for level in [0.0001] * 50 + [0.004] * 50 + [0.5]:  # quiet, talking, then a shout that must not wrap
        sd.mic.callback(np.full((480, 1), level, np.float32) * np.resize([[1], [-1]], (480, 1)), 480, None, None)
    assert audio.recording().heard_speech is heard
    audio.stop_recording(True)
    data = sf.read(str(path))[0]
    assert abs(data[RATE * 3 // 4]) == pytest.approx(0.004 * boost, abs=1e-3)
    assert abs(data[-1]) == pytest.approx(min(1, 0.5 * boost), abs=1e-3) and np.sign(data[-2]) == 1


@pytest.mark.parametrize("keep", [True, False])
def test_records_every_block(sd, tmp_path, keep):
    audio, path = DeviceAudio(Config()), tmp_path / "a.flac"
    audio.start_recording(path)
    for _ in range(100):
        sd.mic.callback(np.full((480, 1), 0.1, np.float32) * np.sign(np.random.randn(480, 1)), 480, None, None)
    assert audio.recording().elapsed == pytest.approx(1.0) and audio.recording().heard_speech
    assert audio.stop_recording(keep) is keep and not sd.mic.open
    assert path.exists() is keep and not list(tmp_path.glob("*.part"))
    if keep:
        assert sf.info(str(path)).frames == RATE


def test_each_step_of_the_volume_slider_sounds_the_same():
    steps = [volume_gain(n / 20) for n in range(1, 21)]
    assert steps[0] == pytest.approx(0.05) and steps[-1] == 1
    assert np.diff(np.log(steps)) == pytest.approx(np.log(20) / 19)


def test_playback_is_raised_then_scaled_by_volume(sd, tmp_path):
    sf.write(str(tmp_path / "q.wav"), np.full(4800, 0.1), RATE)
    audio = DeviceAudio(Config(volume=0.5))
    audio.play(tmp_path / "q.wav")
    assert np.abs(sd.played[0]).max() == pytest.approx(0.4 * volume_gain(0.5), abs=0.005)
    assert audio.playing()
    sd.stream.active = False
    assert not audio.playing()


def test_playback_can_be_cut_short(sd, tmp_path):
    sf.write(str(tmp_path / "q.wav"), np.full(4800, 0.1), RATE)
    audio = DeviceAudio(Config())
    audio.play(tmp_path / "q.wav")
    audio.stop_playing()
    assert not sd.stream.active and not audio.playing()


def test_missing_speaker_does_not_break_chimes(sd):
    def broken(*_, **__):
        raise OSError("gone")
    sd.play = broken
    audio = DeviceAudio(Config())
    audio.chime("sent")
    assert not audio.playing()


def test_the_pigeon_sounds():
    for path in Path(audio_module.__file__).with_name("sounds").glob("*.flac"):
        assert (sf.info(path).samplerate, sf.info(path).channels) == (RATE, 1)
    for name, secs in (("new", 1.5), ("sent", 1.95)):
        sound = CHIMES[name]
        assert len(sound) / RATE == pytest.approx(secs, abs=0.1) and 0.2 < np.abs(sound).max() < 0.9
        assert max(abs(sound[0]), abs(sound[-1])) < 0.01         # or it would click


def device(name, ins=0, outs=0):
    return {"name": name, "max_input_channels": ins, "max_output_channels": outs}


HDMI = device("vc4-hdmi-0: MAI PCM i2s-hifi-0 (hw:0,0)", outs=8)
MIC = device("USB PnP Sound Device: Audio (hw:2,0)", ins=1, outs=2)     # has a headphone socket
SPEAKER = device("UACDemoV1.0: USB Audio (hw:3,0)", outs=2)


def test_picks_the_usb_mic_and_speaker():
    sd = SimpleNamespace(query_devices=lambda: [HDMI, MIC, SPEAKER])
    assert (find_device(sd, "input", "USB"), find_device(sd, "output", "usb")) == (1, 2)
    assert find_device(sd, "output", "PnP") == 1
    sd.query_devices = lambda: [HDMI]
    with pytest.raises(LookupError):
        find_device(sd, "output", "USB")


def test_finds_devices_plugged_in_after_starting(sd, tmp_path):
    sf.write(str(tmp_path / "a.wav"), np.full(4800, 0.1), RATE)
    audio = DeviceAudio(Config(), "USB", "USB")
    with pytest.raises(LookupError):
        audio.start_recording(tmp_path / "a.flac")
    assert not list(tmp_path.glob("*.part"))
    with pytest.raises(SpeakerFailed):
        audio.play(tmp_path / "a.wav")
    assert not audio.playing()
    sd.plugged_in = [HDMI, MIC, SPEAKER]
    audio.play(tmp_path / "a.wav")
    audio.start_recording(tmp_path / "a.flac")
    assert (sd.played[2], sd.mic.device) == (2, 1)


def test_lets_go_of_the_speaker_after_each_sound(sd):
    stops = []
    sd.stop = lambda: stops.append(1)
    audio = DeviceAudio(Config())
    audio.chime("sent")
    assert audio.playing() and not stops
    sd.stream.active = False
    assert not audio.playing() and stops == [1]
    assert not audio.playing() and stops == [1]      # nothing left to let go of


def test_a_busy_speaker_does_not_cut_off_the_mic(sd):
    def busy(*_, **__):
        raise OSError("device busy")
    sd.play, sd._terminate = busy, lambda: sd.mic.close()     # as the real library does
    audio = DeviceAudio(Config())
    audio.open_mic()
    audio.chime("go")
    assert sd.mic.open


def test_default_speaker_changes_while_running(sd, tmp_path):
    """Such as AirPods going back in their case."""
    sf.write(str(tmp_path / "a.wav"), np.full(4800, 0.1), RATE)
    play, looked = sd.play, []
    def gone_until_it_looks_again(*args, **kw):
        if not looked:
            raise OSError("no such device")
        play(*args, **kw)
    sd.play, sd._initialize = gone_until_it_looks_again, lambda: looked.append(1)
    DeviceAudio(Config()).play(tmp_path / "a.wav")
    assert sd.played and looked == [1]


@pytest.mark.parametrize("rate", [16000, 24000, 44100, 48000])
def test_plays_everything_at_one_rate(rate):
    def tone(r):
        return np.sin(2 * np.pi * 440 * np.arange(r) / r).astype(np.float32)
    out = resample(tone(rate), rate)
    assert out.dtype == np.float32 and np.allclose(out, tone(RATE), atol=1e-3)
