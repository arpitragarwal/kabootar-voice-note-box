"""The link to relatives: WhatsApp (whatsapp.py), or the simulator's fake ones."""
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


class Offline(Exception):
    """The link is down. Nothing went out; try again when it is back."""


class NotSent(Exception):
    """This message did not go out, though the link is up. Try it again later."""


class Rejected(Exception):
    """The message can never be sent as it is."""


class Unsure(Exception):
    """It may have gone out. `wa_id` is the id it would have, if known."""

    def __init__(self, wa_id=None, why=""):
        super().__init__(why or "no confirmation")
        self.wa_id = wa_id


class NotYet(Exception):
    """This voice note could not be fetched. It will be offered again."""


@dataclass(frozen=True)
class Incoming:
    chat: str
    wa_id: str
    sender: tuple[str, ...]   # every identity we know: "+15551234567", "123@lid"
    sent_at: float
    name: str = ""            # what they call themselves


class Transport(Protocol):
    def start(self) -> None: ...
    def stop(self) -> None: ...

    def status(self) -> dict:
        """{"state": "connected" | "offline" | "unlinked" | "pairing" | "broken", ...}"""

    def send_voice(self, to: str, ogg: Path, seconds: int, waveform: list[int]) -> str:
        """Returns the message id. Any error but Offline, NotSent or Rejected means 'maybe'."""

    def find_sent(self, to: str, ogg: Path, since: float, wa_id: str | None) -> str | None:
        """For a 'maybe': its id if it did go out, None if it did not, else raises Unsure."""

    def fetch(self) -> list[Incoming]:
        """Voice notes not yet acknowledged. May repeat ones we already have."""

    def collect(self, incoming: Incoming) -> Path:
        """Gets the sound itself. Only called for approved people."""

    def ack(self, incoming: Incoming) -> None:
        """This one is safely stored."""

    def mark_heard(self, chat: str, wa_id: str) -> None:
        """He has listened up to this one: show the sender blue ticks."""
