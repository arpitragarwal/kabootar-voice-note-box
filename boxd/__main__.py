"""The box itself, with no screen. On the Pi, systemd starts it: see deploy/.

    python -m boxd --data DIR                   run the box
    python -m boxd --data DIR --check           test the parts, and show the mic and speaker it would use
    python -m boxd --data DIR --new-password    replace the settings page password and show it

On the Pi, the other options come from /etc/kabootar.env, as KABOOTAR_MIC and so on.

The real buttons are not built yet. Until then the on-screen ones are served to
the Pi itself only; README.md says how to reach them from another computer.
"""
import argparse
import os
import shutil
import sys
import tempfile
from pathlib import Path

import soundfile as sf

from .archive import Archive
from .audio import CHIMES, RATE, DeviceAudio, describe_device, load_mono, make_voice_note, pretend_audio
from .box import Box
from .launch import claim, listen, run
from .settings import Settings, new_password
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
    option("archive", None, metavar="REMOTE:FOLDER", help="rclone destination, e.g. gdrive:Kabootar")
    option("silent", "no", choices=("yes", "no"), help="pretend to have a mic and speaker")
    do = ap.add_mutually_exclusive_group()
    do.add_argument("--check", action="store_true", help="test the parts, then stop")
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
    return good


def main():
    args = parse()
    if args.check:
        sys.exit(0 if check(args) else 1)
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
              lambda cfg: DeviceAudio(cfg, args.mic, args.speaker))
    # Not made here, because what this prints is kept in the Pi's log.
    if not box.store.setting("password"):
        sys.exit("There is no settings password yet. Run this once with --new-password.")
    archive = Archive(box.store, args.data / "archive-batch", args.archive, args.rclone)
    buttons = listen(lambda port: make_server(box, port), args.button_port)
    settings = listen(lambda port: Settings(box, archive, "0.0.0.0", port), args.settings_port)
    print(f"Box running, settings page on port {settings.server.server_address[1]}", flush=True)
    run(box, archive, buttons, settings.server)


if __name__ == "__main__":
    main()
