"""Tells talking from quiet by loudness against the room's background level."""
from collections import deque
from dataclasses import dataclass

import numpy as np


@dataclass
class RecStatus:
    elapsed: float = 0.0
    heard_speech: bool = False
    silence: float = 0.0     # seconds since he last spoke


class SpeechDetector:
    FRAME_S = 0.02
    MIN_LEVEL = 0.008        # quieter than this is never speech
    MAX_FLOOR = 0.02         # so talking from the first instant still counts
    RATIO = 3.0

    def __init__(self, rate):
        self.n = int(rate * self.FRAME_S)
        self.rest = np.zeros(0, dtype=np.float32)
        self.levels = deque(maxlen=150)   # last 3 s
        self.recent = deque(maxlen=10)    # last 0.2 s
        self.status = RecStatus()

    def feed(self, mono):
        data = np.concatenate([self.rest, mono])
        count = len(data) // self.n
        self.rest = data[count * self.n:]
        for frame in data[:count * self.n].reshape(count, self.n):
            level = float(np.sqrt(np.mean((frame - frame.mean()) ** 2)))
            self.levels.append(level)
            floor = min(float(np.percentile(self.levels, 10)), self.MAX_FLOOR)
            self.recent.append(level > max(self.MIN_LEVEL, floor * self.RATIO))
            s = self.status
            s.elapsed += self.FRAME_S
            if sum(self.recent) >= 5:     # a click or knock is shorter than this
                s.heard_speech, s.silence = True, 0.0
            else:
                s.silence += self.FRAME_S
