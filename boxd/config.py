"""Behaviour settings, edited on the settings page and kept in the store."""
from dataclasses import asdict, dataclass
from datetime import datetime, time

LIMITS = {"max_record_s": (10, 180), "end_silence_s": (1, 10), "no_speech_s": (3, 30),
          "hold_replay_s": (1, 5), "max_sends_per_hour": (1, 200), "volume": (0.05, 1)}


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

    def as_dict(self) -> dict:
        return {k: v.strftime("%H:%M") if isinstance(v, time) else v
                for k, v in asdict(self).items()}

    def update(self, changes: dict):
        """Checks everything first, so a bad value changes nothing."""
        checked = {}
        for key, value in changes.items():
            if key in LIMITS:
                low, high = LIMITS[key]
                if isinstance(value, bool) or not isinstance(value, (int, float)) \
                        or not low <= value <= high:
                    raise ValueError(f"{key} must be between {low} and {high}")
                checked[key] = int(value) if key == "max_sends_per_hour" else float(value)
            elif key in ("quiet_start", "quiet_end"):
                try:
                    checked[key] = datetime.strptime(value, "%H:%M").time()
                except (TypeError, ValueError):
                    raise ValueError(f"{key} must be a time like 19:30") from None
            elif key == "quiet_enabled" and isinstance(value, bool):
                checked[key] = value
            else:
                raise ValueError(f"unknown setting {key}")
        for key, value in checked.items():
            setattr(self, key, value)
