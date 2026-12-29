"""The box itself, with no screen. On the Pi, systemd starts it: see deploy/.

    python -m boxd --data DIR                   run the box
    python -m boxd --data DIR --check           test the parts, and show the mic and speaker it would use
    python -m boxd --data DIR --sound-test      play a pigeon, then record 5 seconds and play them back
    python -m boxd --data DIR --new-password    replace the settings page password and show it

On the Pi, the other options come from /etc/kabootar.env, as KABOOTAR_MIC and so on.

It uses the real buttons if this is a Pi. On-screen ones are also served, to the Pi
itself only; README.md says how to reach them from another computer.
"""
import argparse
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

import soundfile as sf

from .archive import Archive
from .audio import CHIMES, RATE, DeviceAudio, describe_device, load_mono, make_mp3, make_voice_note, pretend_audio
from .box import Box
from .buttons import Buttons, find_pins
from .config import Config
from .launch import claim, listen, run
from .settings import HOME, Settings, new_password
from .sim import make_server
from .store import Store
from .whatsapp import DEFAULT_WACLI, VERSION, WhatsApp, wacli_version


def parse(argv=None):
    ap = argparse.ArgumentParser(prog="boxd", description="Kabootar, the box itself")

    def option(name, default, **more):
        ap.add_argument(f"--{name}", default=os.environ.get(f"KABOOTAR_{name.upper()}") or default, **more)

    ap.add_argument("--data", type=Path, required=True, help="where messages, people and settings are kept")
    ap.add_argument("--wacli", type=Path, default=DEFAULT_WACLI, help="where the wacli program is")
    ap.add_argument("--rclone", default="rclone", help="where the rclone program is")
    ap.add_argument("--settings-port", type=int, default=8780, help="open to the home Wi-Fi")
    ap.add_argument("--button-port", type=int, default=8737, help="on-screen buttons; this computer only")
    option("mic", "USB", help="part of the microphone's name")
    option("speaker", "USB", help="part of the speaker's name")
    option("boost", "1", type=float, help="how many times louder to make the microphone")
    option("archive", None, metavar="REMOTE:FOLDER", help="rclone destination, e.g. gdrive:Kabootar")
    option("silent", "no", choices=("yes", "no"), help="pretend to have a mic and speaker")
    do = ap.add_mutually_exclusive_group()
    do.add_argument("--check", action="store_true", help="test the parts, then stop")
    do.add_argument("--sound-test", action="store_true", help="try the mic and speaker, then stop")
    do.add_argument("--new-password", action="store_true", help="replace the settings page password, then stop")
    do.add_argument("--first-password", action="store_true", help="the same, but only if there is none yet")
    return ap.parse_args(argv)


def check(args):
    """Prints one line for each part. False if the box could not work at all."""
    good = True

    def line(ok, what, needed=True):
        nonlocal good
        good = good and (ok or not needed)
        print(f"  {'ok' if ok else 'FAILED' if needed else 'missing':8}{what}")

    try:
        with tempfile.TemporaryDirectory() as tmp:
            wav, ogg = Path(tmp, "a.wav"), Path(tmp, "a.ogg")
            sf.write(str(wav), CHIMES["new"], RATE)
            make_voice_note(wav, ogg)
            load_mono(ogg)
            make_mp3(ogg)
        line(True, "voice-note format")
    except Exception as e:
        line(False, f"voice-note format: {e}")
    found = wacli_version(args.wacli)
    line(found == VERSION, f"wacli {VERSION}" + ("" if found == VERSION else f", found {found or 'none'}"))
    if args.archive:
        line(bool(shutil.which(args.rclone)), "rclone, for the archive", needed=False)
    if args.silent == "yes":
        line(True, "pretend mic and speaker")
    else:
        try:
            import sounddevice  # noqa: F401
            line(True, "sound library")
        except Exception as e:
            line(False, f"sound library: {e}")
        for kind, name in (("input", args.mic), ("output", args.speaker)):
            ok, what = describe_device(kind, name)
            line(ok, what, needed=False)
    try:
        find_pins()
        line(True, "pins for the buttons")
    except Exception as e:
        line(False, f"pins for the buttons: {e}", needed=False)
    return good


def sound_test(audio, mono=time.monotonic, sleep=time.sleep):
    """True if the mic heard someone. Nothing is kept."""
    def wait_while(busy, at_most):
        end = mono() + at_most
        while busy() and mono() < end:
            sleep(0.05)

    print("  Listen for a pigeon cooing. When it ends, talk for 5 seconds.", flush=True)
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp, "test.flac")
        try:
            audio.open_mic()
            wait_while(lambda: not audio.mic_ready(), 10)
            audio.chime("new")
            wait_while(audio.playing, 10)
            audio.start_recording(path)
        except Exception as e:
            print(f"  The mic does not work: {e}", flush=True)
            return False
        wait_while(lambda: audio.recording().elapsed < 5, 12)
        status = audio.recording()
        audio.stop_recording(keep=True)
        if not status.elapsed:
            print("  The mic sent no sound at all.", flush=True)
            return False
        loudest = float(abs(load_mono(path)[0]).max())
        result = "GOOD: the mic heard you" if status.heard_speech else "PROBLEM: too quiet to count as talking"
        print(f"  {result} (loudest sound {loudest:.0%} of full). Playing it back now.", flush=True)
        try:
            audio.play(path)
            wait_while(audio.playing, 10)
        except Exception as e:
            print(f"  The speaker does not work: {e}", flush=True)
        return status.heard_speech


def main():
    args = parse()
    if args.check:
        sys.exit(0 if check(args) else 1)
    if args.sound_test:
        sys.exit(0 if sound_test(DeviceAudio(Config(), args.mic, args.speaker, args.boost)) else 1)
    args.data.mkdir(parents=True, exist_ok=True)
    args.data.chmod(0o700)
    lock = claim(args.data)  # noqa: F841
    if args.new_password or args.first_password:
        store = Store(args.data / "box.db")
        if args.new_password or not store.setting("password"):
            print(f"Settings password, shown only this once: {new_password(store)}")
        return

    transport = WhatsApp(args.data, args.wacli)
    box = Box(args.data, transport, pretend_audio if args.silent == "yes" else
              lambda cfg: DeviceAudio(cfg, args.mic, args.speaker, args.boost))
    # Not made here, because what this prints is kept in the Pi's log.
    if not box.store.setting("password"):
        sys.exit("There is no settings password yet. Run this once with --new-password.")
    archive = Archive(box.store, args.data / "archive-batch", args.archive, args.rclone)
    on_screen = listen(lambda port: make_server(box, port), args.button_port)
    settings = listen(lambda port: Settings(box, archive, HOME, port), args.settings_port)
    print(f"Box running, settings page on port {settings.server.server_address[1]}", flush=True)
    buttons = Buttons(box)
    buttons.start()
    try:
        run(box, archive, on_screen, settings.server)
    finally:
        buttons.stop()


if __name__ == "__main__":
    main()
