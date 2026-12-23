"""The real buttons and their lights, on the Raspberry Pi's own pins.

Pressing a button joins its press pin to ground. The lights run on 5V, which
would damage a pin, so each light pin only switches a transistor.
"""
import threading
import time
from datetime import timedelta
from glob import glob

# GPIO numbers of the press and the light, for buttons 1 to 8. README.md has the
# places on the Pi's header. A button that isn't wired never looks pressed.
PINS = ((17, 18), (27, 23), (22, 24), (5, 25), (6, 12), (13, 16), (19, 20), (26, 21))
# A press makes the contacts bounce, for up to 11 ms on the first real button.
# The shortest real press or gap in the same test was 68 ms.
SETTLE = timedelta(milliseconds=20)
BLINK_S = 0.4
RETRY_S = 5


class NoPins(Exception):
    """This computer is not a Raspberry Pi."""


def find_pins():
    """The device that controls the header. Raises something readable if there is none."""
    paths = sorted(glob("/dev/gpiochip*"))
    if paths:
        import gpiod     # only on Linux
        for path in paths:
            with gpiod.Chip(path) as chip:
                if chip.get_info().label.startswith("pinctrl-"):
                    return path
    raise NoPins("this computer has none")


class Buttons:
    """Passes presses to the box and shows its lights, on a thread of its own."""

    def __init__(self, box, log=print):
        self.box, self.log = box, log
        self._pulsing = {}       # slot -> when its light began to pulse
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="buttons", daemon=True)

    def start(self):
        self._thread.start()

    def stop(self):
        self._stop.set()
        self._thread.join(timeout=5)

    def _run(self):
        said = None
        while not self._stop.is_set():
            try:
                self._watch()
            except NoPins:
                return
            except Exception as e:
                if str(e) != said:
                    said = str(e)
                    self.log(f"the real buttons are not working: {e}")
                self._stop.wait(RETRY_S)

    def _watch(self):
        path = find_pins()
        import gpiod
        from gpiod.line import Bias, Direction, Edge, Value
        slots = {press: slot for slot, (press, _) in enumerate(PINS)}

        def show(lit):
            pins.set_values({light: Value.ACTIVE if slot in lit else Value.INACTIVE
                             for slot, (_, light) in enumerate(PINS)})

        with gpiod.request_lines(path, consumer="kabootar", config={
            tuple(slots): gpiod.LineSettings(
                direction=Direction.INPUT, bias=Bias.PULL_UP, active_low=True,
                edge_detection=Edge.BOTH, debounce_period=SETTLE),
            tuple(light for _, light in PINS): gpiod.LineSettings(
                direction=Direction.OUTPUT, output_value=Value.INACTIVE),
        }) as pins:
            self.log("real buttons ready")
            shown = set()
            while not self._stop.is_set():
                if pins.wait_edge_events(0.05):
                    for event in pins.read_edge_events():
                        # Rising means pressed, because of active_low.
                        down = event.event_type is event.Type.RISING_EDGE
                        self.box.button("press" if down else "release", slots[event.line_offset])
                lit = self._lit(time.monotonic())
                if lit != shown:
                    show(lit)
                    shown = lit
            show(set())

    def _lit(self, now):
        """The slots whose light is on at this moment. A pulse always begins lit."""
        lights = self.box.view["lights"]
        self._pulsing = {slot: self._pulsing.get(slot, now)
                         for slot, how in lights.items() if how == "pulse"}
        return {slot for slot in lights
                if slot not in self._pulsing or (now - self._pulsing[slot]) % (2 * BLINK_S) < BLINK_S}
