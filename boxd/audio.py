"""Sound in and out, and conversion to WhatsApp's voice-note format."""
import io
import os
import queue
import time
from pathlib import Path

import numpy as np
import soundfile as sf

from .config import LIMITS
from .controller import SpeakerFailed
from .speech import RecStatus, SpeechDetector

RATE = 48000
MIC_WAIT_S = 3.0      # longest wait for the first sound from a mic
TAIL_S = 1.0          # quiet kept after the last word, which may have trailed off softly


def _tones(*notes, gain=0.25):
    out = []
    for freq, secs in notes:
        t = np.arange(int(RATE * secs)) / RATE
        fade = np.minimum(1, np.minimum(t, secs - t) / 0.01)
        out.append(np.sin(2 * np.pi * freq * t) * fade * gain)
    return np.concatenate(out).astype(np.float32)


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


def _pigeon(name):
    return load_mono(Path(__file__).with_name("sounds") / f"{name}.flac")[0]


CHIMES = {
    "go": _tones((880, 0.15)),
    # A chime, and then a pigeon flies off with his message.
    "sent": np.concatenate([_tones((523, 0.1), (659, 0.1), (784, 0.2)), _pigeon("flap")]),
    "new": _pigeon("coo"),
    "no": _tones((220, 0.25)),
    # For the parents, when they move the volume slider. Nothing he does sounds like it.
    "volume": _tones((587, 0.15), (440, 0.25)),
    # Between two messages: a pause, one soft ding, a pause.
    "next": np.concatenate([_tones((0, 0.4)), _tones((660, 0.25), gain=0.15), _tones((0, 0.4))]),
}


def resample(data, rate):
    """To RATE. USB speakers often refuse the 16 kHz that some phones record at."""
    if rate == RATE:
        return data
    n = max(1, round(len(data) * RATE / rate))
    return np.fft.irfft(np.fft.rfft(data), n).astype(np.float32) * (n / len(data))


def volume_gain(volume):
    """What the volume setting multiplies the sound by.

    Ears hear ratios, so equal steps of the slider have to be equal ratios. Both
    ends stay as they are: 1 is the sound itself, and the lowest is still heard.
    """
    low = LIMITS["volume"][0]
    return low ** ((1 - volume) / (1 - low))


def level_out(data):
    """Bring quiet messages up, by at most 4x."""
    peak = float(np.abs(data).max())
    return data * min(4.0, 0.9 / peak) if peak > 0 else data


def waveform(data, bars=64):
    """64 levels, 0..100, that WhatsApp draws in the message bubble."""
    peaks = np.array([np.abs(c).max() if len(c) else 0 for c in np.array_split(data, bars)])
    top = peaks.max()
    return [int(round(100 * p / top)) if top > 0 else 0 for p in peaks]


def trim_end(data, rate):
    """Without the wait that told the box he had finished.

    Compares the end with the quietest moment of the same recording, at the pitches
    of a voice, so soft talking and quiet mics count too. If talking does not stand
    out clearly from the room, nothing is cut: silence is better than a lost word.
    """
    n = rate // 50                                            # 20 ms
    count = len(data) // n
    if count < 50:
        return data
    power = np.abs(np.fft.rfft(data[:count * n].reshape(count, n) * np.hanning(n), axis=1)) ** 2
    pitch = np.fft.rfftfreq(n, 1 / rate)
    level = np.sqrt(power[:, (pitch >= 300) & (pitch <= 4000)].sum(axis=1)) / n

    level = np.convolve(level, np.ones(5) / 5, "valid")       # over 0.1 s, as short as the gaps between words
    room = max(float(level.min()), 1e-5)
    if np.percentile(level, 95) < 12 * room:
        return data
    last = np.flatnonzero(level > 4 * room)[-1] + 5
    return data[:last * n + int(TAIL_S * rate)]


def make_voice_note(src: Path, dst: Path):
    """Full-quality recording -> OGG/Opus, without the silence at its end.

    Returns (whole seconds, waveform). The recording itself is left as it is.
    """
    data, rate = load_mono(src)
    data = trim_end(data, rate)
    with sf.SoundFile(str(dst), "w", rate, 1, format="OGG", subtype="OPUS") as f:
        for i in range(0, len(data), rate):  # one second at a time
            f.write(data[i:i + rate])
    flush_to_disk(dst)
    return max(1, round(len(data) / rate)), waveform(data)


def make_mp3(src) -> bytes:
    """For a parent's phone, as loud as on the box. Not every browser can play WhatsApp's format."""
    data, rate = load_mono(src)
    data, out = level_out(data), io.BytesIO()
    with sf.SoundFile(out, "w", rate, 1, format="MP3") as f:
        for i in range(0, len(data), rate):
            f.write(data[i:i + rate])
    return out.getvalue()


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


def find_device(sd, kind, name):
    """The number of the first `kind` ("input" or "output") device with `name` in its name.

    USB mics often have a headphone socket, so one that does only this is preferred.
    """
    other = "output" if kind == "input" else "input"
    fits = [(d[f"max_{other}_channels"] > 0, i) for i, d in enumerate(sd.query_devices())
            if name.lower() in d["name"].lower() and d[f"max_{kind}_channels"] > 0]
    if not fits:
        raise LookupError(f"no {'microphone' if kind == 'input' else 'speaker'} with "
                          f"\"{name}\" in its name is plugged in")
    return min(fits)[1]


def describe_device(kind, name):
    """(whether it can be used, one line about it)"""
    label = "mic" if kind == "input" else "speaker"
    try:
        import sounddevice as sd
        device = find_device(sd, kind, name)
        try:
            getattr(sd, f"check_{kind}_settings")(device=device, channels=1, dtype="float32", samplerate=RATE)
        except Exception as e:
            return False, f"{label}: {sd.query_devices(device)['name']} does not work at {RATE} Hz: {e}"
        return True, f"{label}: {sd.query_devices(device)['name']}"
    except Exception as e:
        return False, f"{label}: {e}"


class DeviceAudio:
    """The real microphone and speaker.

    `mic` and `speaker` are part of a device's name. Without one, the system's
    default is used, which on a Pi can be a screen that is not there.
    `boost` makes a quiet mic louder, or talking would be taken for silence.
    """

    def __init__(self, cfg, mic=None, speaker=None, boost=1.0):
        import sounddevice
        self.sd, self.cfg, self.boost = sounddevice, cfg, boost
        self.names = {"input": mic, "output": speaker}
        self._blocks = queue.SimpleQueue()
        self._rec = self._in = self._out = None

    def _use(self, kind, start):
        """start(device), looking again at what is plugged in if that fails."""
        def find():
            return find_device(self.sd, kind, self.names[kind]) if self.names[kind] else None
        try:
            return start(find())
        except Exception:
            if kind == "output" and self._in:
                raise            # looking again would cut off the mic, and he is about to talk
            # The sound library only looks when it starts. Nothing may be playing meanwhile.
            self._out = None
            self.sd.stop()
            self.sd._terminate()
            self.sd._initialize()
            return start(find())

    def _start_output(self, data):
        self._out = None
        data = np.clip(data * volume_gain(self.cfg.volume), -1, 1)
        self._use("output", lambda device: self.sd.play(data, RATE, device=device))
        self._out = self.sd.get_stream()

    def play(self, path):
        data = level_out(resample(*load_mono(path)))
        try:
            self._start_output(data)
        except Exception as e:
            raise SpeakerFailed(e) from e

    def chime(self, name):
        try:
            self._start_output(CHIMES[name])
        except Exception as e:   # a lost speaker must not stop a message sending
            print(f"speaker failed: {e}")

    def playing(self):
        """Lets go of the speaker once a sound has ended, or nothing else on the Pi could use it."""
        if self._out and not self._out.active:
            self._out = None
            self.sd.stop()
        return bool(self._out)

    def stop_playing(self):
        self._out = None
        self.sd.stop()

    def open_mic(self):
        self.close_mic()
        self._blocks = blocks = queue.SimpleQueue()

        def start(device):
            self._in = self.sd.InputStream(
                samplerate=RATE, channels=1, dtype="float32", device=device,
                callback=lambda data, *_: blocks.put(np.clip(data[:, 0] * self.boost, -1, 1)))
            self._in.start()

        try:
            self._use("input", start)
        except Exception:
            self.close_mic()
            raise
        self._ready, self._ready_by = False, time.monotonic() + MIC_WAIT_S

    def mic_ready(self):
        """Bluetooth sends perfect silence until it has switched to its mic. A real room never does."""
        while not self._ready:
            try:
                self._ready = bool(self._blocks.get_nowait().any())
            except queue.Empty:
                break
        return self._ready or time.monotonic() > self._ready_by

    def close_mic(self):
        mic, self._in = self._in, None
        if mic:
            try:
                mic.close()
            except Exception as e:
                print(f"closing the microphone failed: {e}")

    def start_recording(self, path):
        """Keeps only what is heard from now on."""
        if not self._in:
            self.open_mic()
        try:
            while not self._blocks.empty():
                self._blocks.get_nowait()
            self._rec = _Recording(path)
        except Exception:
            self.close_mic()
            raise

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

    def stop_playing(self):
        self.until = self.mono()

    def open_mic(self):
        pass

    def mic_ready(self):
        return True

    def close_mic(self):
        pass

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


def pretend_audio(_cfg):
    """For trying the box with no mic or speaker: he always "talks" for 3 seconds."""
    audio = SilentAudio(time.monotonic)
    audio.mic = _tones((300, 3.0))
    return audio
