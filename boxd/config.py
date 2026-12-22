"""Behaviour settings. The settings page will edit these later."""
from dataclasses import dataclass
from datetime import datetime, time


@dataclass
class Config:
    max_record_s: float = 60.0      # longest single message
    end_silence_s: float = 3.0      # quiet after talking that ends a message
    no_speech_s: float = 6.0        # give up if he never talks
    hold_replay_s: float = 2.0      # hold without talking to replay
    max_sends_per_hour: int = 30    # across all people
    volume: float = 0.7             # 0..1
    quiet_start: time = time(19, 30)
    quiet_end: time = time(6, 30)
    quiet_enabled: bool = True

    def is_quiet(self, epoch: float) -> bool:
        if not self.quiet_enabled or self.quiet_start == self.quiet_end:
            return False
        t = datetime.fromtimestamp(epoch).time()
        if self.quiet_start < self.quiet_end:
            return self.quiet_start <= t < self.quiet_end
        return t >= self.quiet_start or t < self.quiet_end
