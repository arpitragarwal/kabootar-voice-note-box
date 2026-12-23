"""The real buttons, with a stand-in for the Pi's pins."""
import enum
import re
import sys
import threading
import time
import types
from pathlib import Path
from types import SimpleNamespace

import pytest

from boxd import buttons
from boxd.buttons import BLINK_S, PINS, Buttons

DEPLOY = Path(__file__).parent.parent / "deploy"


class Edge(enum.Enum):
    RISING_EDGE = 1
    FALLING_EDGE = 2


class Pins:
    """What gpiod.request_lines returns."""

    def __init__(self):
        self.events, self.values, self.config, self.broken = [], {}, None, None
        self.released = threading.Event()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.released.set()

    def wait_edge_events(self, timeout):
        if self.broken:
            raise self.broken
        if not self.events:
            time.sleep(0.005)
        return bool(self.events)

    def read_edge_events(self):
        events, self.events = self.events, []
        return events

    def set_values(self, values):
        self.values.update(values)

    def moves(self, pin, edge):
        self.events = self.events + [SimpleNamespace(line_offset=pin, event_type=edge, Type=Edge)]

    def lit(self):
        return {pin for pin, value in self.values.items() if value == "ACTIVE"}


def until(true):
    end = time.monotonic() + 5
    while not true():
        assert time.monotonic() < end
        time.sleep(0.005)


@pytest.fixture
def rig(monkeypatch):
    pins, labels = Pins(), {"/dev/gpiochip0": "gpio-brcmstb", "/dev/gpiochip4": "pinctrl-rp1"}

    class Chip:
        def __init__(self, path):
            self.path = path

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def get_info(self):
            return SimpleNamespace(label=labels[self.path])

    def request_lines(path, consumer, config):
        assert labels[path] == "pinctrl-rp1"
        pins.config = config
        return pins

    names = lambda *all: SimpleNamespace(**{n: n for n in all})     # noqa: E731
    line = types.ModuleType("gpiod.line")
    line.Bias, line.Direction = names("PULL_UP"), names("INPUT", "OUTPUT")
    line.Edge, line.Value = names("BOTH"), names("ACTIVE", "INACTIVE")
    gpiod = types.ModuleType("gpiod")
    gpiod.Chip, gpiod.request_lines, gpiod.line = Chip, request_lines, line
    gpiod.LineSettings = lambda **settings: settings
    monkeypatch.setitem(sys.modules, "gpiod", gpiod)
    monkeypatch.setitem(sys.modules, "gpiod.line", line)
    monkeypatch.setattr(buttons, "glob", lambda _: list(labels))
    monkeypatch.setattr(buttons, "RETRY_S", 0.01)

    happened, log = [], []
    box = SimpleNamespace(view={"lights": {}}, button=lambda kind, slot: happened.append((kind, slot)))
    b = Buttons(box, log=log.append)
    yield SimpleNamespace(pins=pins, labels=labels, box=box, b=b, happened=happened, log=log)
    if b._thread.is_alive():
        b.stop()


def test_presses_reach_the_box(rig):
    rig.b.start()
    for slot, (press, _) in enumerate(PINS):
        rig.pins.moves(press, Edge.RISING_EDGE)
        rig.pins.moves(press, Edge.FALLING_EDGE)
        until(lambda: rig.happened[-2:] == [("press", slot), ("release", slot)])
    presses = rig.pins.config[tuple(press for press, _ in PINS)]
    # Pressed joins the pin to ground, so it must rest high and count low as pressed.
    assert presses["bias"] == "PULL_UP" and presses["active_low"]


def test_lights_follow_the_box_and_go_out_when_it_stops(rig):
    rig.b.start()
    rig.box.view = {"lights": {0: "on", 3: "on"}}
    until(lambda: rig.pins.lit() == {PINS[0][1], PINS[3][1]})
    rig.box.view = {"lights": {3: "on"}}
    until(lambda: rig.pins.lit() == {PINS[3][1]})
    rig.b.stop()
    assert rig.pins.lit() == set() and rig.pins.released.is_set()


def test_a_pulse_begins_lit_and_blinks(rig):
    rig.box.view = {"lights": {1: "pulse", 2: "on"}}
    for now, lit in ((100.3, {1, 2}), (100.3 + BLINK_S * 1.1, {2}), (100.3 + BLINK_S * 2.1, {1, 2})):
        assert rig.b._lit(now) == lit
    rig.box.view = {"lights": {}}
    assert rig.b._lit(103) == set()
    rig.box.view = {"lights": {1: "pulse"}}
    assert rig.b._lit(103.5) == {1}


def test_trouble_is_reported_once_and_tried_again(rig):
    rig.pins.broken = OSError("pin is busy")
    rig.b.start()
    until(lambda: len(rig.log) >= 6)
    assert [m for m in rig.log if "busy" in m] == ["the real buttons are not working: pin is busy"]
    rig.pins.broken = None
    rig.pins.moves(PINS[0][0], Edge.RISING_EDGE)
    until(lambda: rig.happened == [("press", 0)])


def test_a_computer_with_no_pins_has_no_real_buttons(rig):
    rig.labels.clear()
    rig.b.start()
    rig.b._thread.join(5)
    assert not rig.b._thread.is_alive() and not rig.log


def test_the_wiring_makes_sense():
    used = [pin for pair in PINS for pin in pair]
    assert len(set(used)) == 16
    # 0 and 1 are reserved, 2 and 3 have strong resistors, 14 and 15 are the Pi's console.
    assert not set(used) & {0, 1, 2, 3, 14, 15} and max(used) <= 27


def test_the_box_may_use_the_pins():
    assert "SupplementaryGroups=audio gpio\n" in (DEPLOY / "kabootar.service").read_text()
    assert 'SupplementaryGroups="audio gpio"' in (DEPLOY / "on-pi.sh").read_text()
    assert re.search(r"^gpiod==", (DEPLOY / "requirements.txt").read_text(), re.M)
