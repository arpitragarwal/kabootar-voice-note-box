"""Sound in and out, and conversion to WhatsApp's voice-note format."""
import os
import queue
from pathlib import Path

import numpy as np
import soundfile as sf

from .speech import RecStatus, SpeechDetector

RATE = 48000


def _tones(*notes, gain=0.25):
    out = []
    for freq, secs in notes:
        t = np.arange(int(RATE * secs)) / RATE
        fade = np.minimum(1, np.minimum(t, secs - t) / 0.01)
        out.append(np.sin(2 * np.pi * freq * t) * fade * gain)
    return np.concatenate(out).astype(np.float32)


CHIMES = {
    "go": _tones((880, 0.15)),
    "sent": _tones((523, 0.1), (659, 0.1), (784, 0.2)),
    "new": _tones((784, 0.15), (988, 0.15), (784, 0.15), (988, 0.3)),
    "no": _tones((220, 0.25)),
}


def flush_to_disk(path):
    """Without this, pulling the plug can leave an empty file behind."""
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def load_mono(path):
    data, rate = sf.read(str(path), dtype="float32", always_2d=True)
    if not len(data):
        raise ValueError("empty audio file")
    return data.mean(axis=1), rate


def level_out(data):
    """Bring quiet messages up, by at most 4x."""
    peak = float(np.abs(data).max())
    return data * min(4.0, 0.9 / peak) if peak > 0 else data


def waveform(data, bars=64):
    """64 levels, 0..100, that WhatsApp draws in the message bubble."""
    peaks = np.array([np.abs(c).max() if len(c) else 0 for c in np.array_split(data, bars)])
    top = peaks.max()
    return [int(round(100 * p / top)) if top > 0 else 0 for p in peaks]


def make_voice_note(src: Path, dst: Path):
    """Full-quality recording -> OGG/Opus. Returns (whole seconds, waveform)."""
    data, rate = load_mono(src)
    with sf.SoundFile(str(dst), "w", rate, 1, format="OGG", subtype="OPUS") as f:
        for i in range(0, len(data), rate):  # one second at a time
            f.write(data[i:i + rate])
    flush_to_disk(dst)
    return max(1, round(len(data) / rate)), waveform(data)


class _Recording:
    """Writes sound to a temporary file; renamed only when complete."""

    def __init__(self, path):
        self.path = Path(path)
        self.tmp = self.path.with_suffix(".part")
        self.file = sf.SoundFile(str(self.tmp), "w", RATE, 1, format="FLAC", subtype="PCM_16")
        self.detector = SpeechDetector(RATE)

    def add(self, block):
        self.file.write(block)
        self.detector.feed(block)

    def finish(self, keep):
        self.file.close()
        if keep:
            flush_to_disk(self.tmp)
            self.tmp.replace(self.path)
            flush_to_disk(self.path.parent)
        else:
            self.tmp.unlink(missing_ok=True)
        return keep


class DeviceAudio:
    """The real microphone and speaker."""

    def __init__(self, cfg, input_device=None, output_device=None):
        import sounddevice
        self.sd, self.cfg = sounddevice, cfg
        self.input_device, self.output_device = input_device, output_device
        self._blocks = queue.SimpleQueue()
        self._rec = self._in = self._out = None

    def _start_output(self, data, rate):
        self._out = None
        self.sd.play(np.clip(data * self.cfg.volume, -1, 1), rate, device=self.output_device)
        self._out = self.sd.get_stream()

    def play(self, path):
        data, rate = load_mono(path)
        self._start_output(level_out(data), rate)

    def chime(self, name):
        try:
            self._start_output(CHIMES[name], RATE)
        except Exception as e:   # a lost speaker must not stop a message sending
            print(f"speaker failed: {e}")

    def playing(self):
        return bool(self._out and self._out.active)

    def start_recording(self, path):
        self._blocks = blocks = queue.SimpleQueue()
        rec = _Recording(path)
        try:
            self._in = self.sd.InputStream(
                samplerate=RATE, channels=1, dtype="float32", device=self.input_device,
                callback=lambda data, *_: blocks.put(data[:, 0].copy()))
            self._in.start()
        except Exception:
            rec.finish(keep=False)
            raise
        self._rec = rec

    def recording(self) -> RecStatus:
        while True:
            try:
                self._rec.add(self._blocks.get_nowait())
            except queue.Empty:
                return self._rec.detector.status

    def stop_recording(self, keep):
        rec = self._rec
        try:
            self._in.stop()
            self._in.close()
            self.recording()     # collect the last blocks
        finally:
            self._rec = self._in = None
            saved = rec.finish(keep)
        return saved


class SilentAudio:
    """No devices: playback only takes time, and the mic 'hears' a given clip."""

    def __init__(self, mono):
        self.mono, self.until, self.log = mono, 0.0, []
        self.mic = np.zeros(0, dtype=np.float32)
        self._rec = None

    def _busy_for(self, secs, what):
        self.until = self.mono() + secs
        self.log.append(what)

    def play(self, path):
        data, rate = load_mono(path)
        self._busy_for(len(data) / rate, Path(path).name)

    def chime(self, name):
        self._busy_for(len(CHIMES[name]) / RATE, name)

    def playing(self):
        return self.mono() < self.until

    def start_recording(self, path):
        self._rec, self._t0, self._pos = _Recording(path), self.mono(), 0

    def recording(self):
        end = int((self.mono() - self._t0) * RATE)
        block = np.zeros(max(0, end - self._pos), dtype=np.float32)
        heard = self.mic[self._pos:end]
        block[:len(heard)] = heard
        self._pos = max(end, self._pos)
        self._rec.add(block)
        return self._rec.detector.status

    def stop_recording(self, keep):
        self.recording()
        rec, self._rec = self._rec, None
        return rec.finish(keep)
