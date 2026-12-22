"""The link to relatives. WhatsApp (wacli) goes behind this in milestone 2."""
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


class Offline(Exception):
    """The message definitely did not go out. Safe to try again."""


class Rejected(Exception):
    """The message can never be sent as it is."""


@dataclass
class Incoming:
    wa_id: str
    sender: tuple[str, ...]   # every identity we know: phone, LID
    path: Path
    sent_at: float


class Transport(Protocol):
    def send_voice(self, to: str, ogg: Path, seconds: int, waveform: list[int]) -> str:
        """Returns the message id. Any error except Offline or Rejected means 'maybe sent'."""

    def find_sent(self, to: str, ogg: Path, since: float) -> str | None:
        """Id of a message that did go out, None if it did not. Raises Offline if unknown."""

    def fetch(self) -> list[Incoming]:
        """Voice notes not yet acknowledged. May repeat ones we already have."""

    def ack(self, incoming: Incoming) -> None:
        """This one is safely stored, or deliberately ignored."""
