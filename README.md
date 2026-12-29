# Kabootar

Kabootar (Hindi for "pigeon") is a toddler's voice-note box: photo buttons that send and play WhatsApp voice notes. [How it works](OVERVIEW.md) explains it in pictures.

Try it on a Mac with its own mic and speaker, then open http://localhost:8737:

    .venv/bin/python -m boxd.sim

The settings page is at http://localhost:8780. Its password is printed in the terminal the first time.

With real WhatsApp (needs the box's own number on a phone, never a family member's):

    .venv/bin/python -m boxd.sim --whatsapp

Link it on the settings page. Add `--lan` to open that page from a phone on the same Wi-Fi, `--new-password` if you lose the password, and `--archive gdrive:Kabootar` to copy every message to Google Drive once [rclone](https://rclone.org) is installed and signed in with [your own Google client](#google-drive-archive).

First-time setup:

    python3 -m venv .venv && .venv/bin/pip install -e '.[dev]'

Tests:

    .venv/bin/pytest

WhatsApp goes through [wacli](https://wacli.sh) 0.29.0, exactly that version. On an Apple silicon Mac:

    mkdir -p .tools/wacli-0.29.0
    curl -LO https://github.com/openclaw/wacli/releases/download/v0.29.0/wacli_0.29.0_darwin_arm64.tar.gz
    echo "133f8b6491fa23158a98dc3fffd7e380041c00342b270e3f13e19a4379f40b8e  wacli_0.29.0_darwin_arm64.tar.gz" | shasum -c
    tar -xzf wacli_0.29.0_darwin_arm64.tar.gz -C .tools/wacli-0.29.0

## On the Raspberry Pi

*Running on a real Pi 5 since 2026-12-22, and it came back by itself after its plug was pulled. Lost Wi-Fi is still to try there.*

1. With [Raspberry Pi Imager](https://www.raspberrypi.com/software/), write **Raspberry Pi OS Lite (64-bit)** to the SD card. In its settings, name the Pi `kabootar`, choose a user name, add your Wi-Fi, and turn on SSH.
2. Put the card in the Pi, plug it in, and wait a few minutes.
3. On the Mac, in this folder, with your user name for NAME:

       deploy/install.sh NAME@kabootar.local

   If the Pi has another name, such as `raspberrypi`, use that in place of `kabootar` here and below. It ends by showing the settings page's address and password. Run it again to update the Pi, or with `--new-password` if you lose the password. Messages, people and settings on the Pi are kept.
4. Open the settings page on your phone, link WhatsApp and add people. Unlink the Mac from the box's WhatsApp first, so that only one box answers. Open WhatsApp on the box's phone now and then, or the link expires.

Buttons do nothing during quiet hours, 19:30 to 6:30 unless you change them. To press on-screen ones from the Mac, run this, leave it open, and go to http://localhost:8747.

    ssh -L 8747:localhost:8737 NAME@kabootar.local

### Wiring the buttons

Shut the Pi down (`ssh -t NAME@kabootar.local sudo poweroff`) and unplug it first. These are places on its 40-pin header, where pin 1 is at the end away from the USB ports, in the row nearer the middle of the board.

| Button | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 | 10 |
|---|---|---|---|---|---|---|---|---|---|---|
| Press, header pin | 11 | 13 | 15 | 29 | 31 | 33 | 35 | 37 | 7 | 21 |
| Light, header pin | 12 | 16 | 18 | 22 | 32 | 36 | 38 | 40 | 19 | 23 |
| Press, GPIO number | 17 | 27 | 22 | 5 | 6 | 13 | 19 | 26 | 4 | 9 |
| Light, GPIO number | 18 | 23 | 24 | 25 | 12 | 16 | 20 | 21 | 10 | 11 |

- **Press:** one tab of the button's switch to its press pin, the other to ground (pin 9). Either way round.
- **Light:** one tab to its light pin, the other to ground. It only works one way round, so swap the two if it stays dark. The 5V lights in our buttons (EG STARTS, 30 mm) also work on the 3.3V a light pin gives. Never connect 5V (pins 2 and 4) to any of these pins: it would damage the Pi.

On our buttons, the press tabs come out of the gray block, and the light tabs stand in the colored plastic beside it. Swapping the pairs makes a press do nothing, and can overload the light pin.

No soldering is needed: a 40-pin ribbon cable joins the Pi to a screw-terminal board (Freenove FNK0080), and push-on connectors (2.8 mm) go on the buttons. The board is labelled with GPIO numbers, and has a small light for each pin. A press pin's light goes off while its button is held. Match the ribbon cable's edge stripe to pin 1 at both ends, because a cable the wrong way round can destroy the Pi.

Not all the buttons have to be wired. The pins are set in [`boxd/buttons.py`](boxd/buttons.py).

Options such as the archive, and which mic and speaker to use, are in `/etc/kabootar.env` on the Pi. To try a Pi with no mic or speaker, set `KABOOTAR_SILENT=yes` there.

If the Pi keeps dropping off a Wi-Fi that has several access points, keep it on the one it is using now. The install puts things back if the Pi can't reconnect. `--unlock-wifi` lets it choose again.

    deploy/install.sh NAME@kabootar.local --lock-wifi

If that access point is ever replaced, the Pi stays offline until you run this on the Pi itself: `sudo bash /opt/kabootar/pi-wifi.sh unlock`

To see what the box is doing:

    ssh NAME@kabootar.local journalctl -u kabootar -f

### Google Drive archive

The archive needs its own Google client, because the one that comes with rclone [stops working during 2026](https://rclone.org/drive/#making-your-own-client-id). Both steps here use the Google account that will hold the archive:

1. On Google's [Personal setup page](https://console.cloud.google.com/auth/overview/personal), create a **Desktop app** client, and save its ID and secret, which is shown only once. An "External" app would have to be published first, or its sign-in ends after 7 days.
2. Turn on the [Drive API](https://console.cloud.google.com/apis/library/drive.googleapis.com) for the project that page made.

Then sign in on the Pi through the Mac's browser. The first line opens a session on the Pi. The others run inside it, and the last prints a link to open on the Mac. `drive.file` means the box can only see files it put there itself.

    ssh -L 53682:127.0.0.1:53682 NAME@kabootar.local
    sudo -H -u boxd bash
    cd; rclone config create gdrive drive scope drive.file client_id ID client_secret SECRET >/dev/null

Type `exit` to leave the box's account, set `KABOOTAR_ARCHIVE=gdrive:Kabootar` in `/etc/kabootar.env` and run `sudo systemctl restart kabootar`.

## Private files

Simulator recordings stay in `sim-data/`; delete that folder to start over. `whatsapp-data/` holds real messages and the box's WhatsApp keys, so keep it private.
