"""The real-device code, against a stand-in for the sound library."""
import sys
from types import SimpleNamespace

import numpy as np
import pytest
import soundfile as sf

from boxd.audio import RATE, DeviceAudio
from boxd.config import Config


@pytest.fixture
def sd(monkeypatch):
    fake = SimpleNamespace(stream=SimpleNamespace(active=True), played=None, mic=None)

    class InputStream:
        def __init__(self, callback, **_):
            self.callback, self.open = callback, True
            fake.mic = self

        def start(self): pass
        def stop(self): pass
        def close(self): self.open = False

    fake.InputStream = InputStream
    fake.play = lambda data, rate, device=None: setattr(fake, "played", (data, rate))
    fake.get_stream = lambda: fake.stream
    monkeypatch.setitem(sys.modules, "sounddevice", fake)
    return fake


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


def test_playback_is_raised_then_scaled_by_volume(sd, tmp_path):
    sf.write(str(tmp_path / "q.wav"), np.full(4800, 0.1), RATE)
    audio = DeviceAudio(Config(volume=0.5))
    audio.play(tmp_path / "q.wav")
    assert np.abs(sd.played[0]).max() == pytest.approx(0.2, abs=0.01)
    assert audio.playing()
    sd.stream.active = False
    assert not audio.playing()


def test_missing_speaker_does_not_break_chimes(sd):
    def broken(*_, **__):
        raise OSError("gone")
    sd.play = broken
    audio = DeviceAudio(Config())
    audio.chime("sent")
    assert not audio.playing()
