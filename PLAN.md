# Kabootar: build plan

2026-12-21. Based on the [proposal doc](docs/proposal.md), changed to use the Raspberry Pi 5 already on hand.

## What we're building

A box with one lit photo button per relative. Pressing a lit button plays that person's voice notes. Pressing an unlit one records a voice note to them. Relatives use ordinary WhatsApp.

```
buttons + lights ──┐
USB mic ───────────┤   boxd (ours, Python)          wacli (existing)
USB speaker ───────┘   buttons, audio, queues  <──> WhatsApp link  <──> relatives
                           │            │
                     settings page   archive (rclone) ──> Google Drive
```

## What the Pi 5 changes

| Topic | Effect on the build |
|---|---|
| Cost | No Pi 4 to buy, about $35 less. |
| Sound | The Pi 5 has no analogue audio output, so the speaker must be USB. The proposal already assumes that. |
| Power | Without a 5V/5A supply, all USB ports share 600 mA; with one, 1.6 A. Use the official 27W supply so the speaker and mic have headroom. |
| Buttons | The Pi 5 can run extra I2C buses. Each 4-button board gets its own bus, so the second board needs **no trace cut and no $6.95 adapter**. |
| Clock | It has no battery, so after a power cut with no Wi-Fi the time is behind until Wi-Fi returns, and quiet hours shift with it. The Pi 5 has a socket for a small clock battery if this matters. |
| Heat | It will sit in a closed box, so plan for vents and probably the active cooler. Measure before sealing. |

Button board wiring (3.3 V, no solder, STEMMA QT to female-socket cables):

| Board | Bus | Data / clock | Header pins (3.3V, data, clock, ground) |
|---|---|---|---|
| 1 (people 1–4) | `i2c1` | GPIO2 / GPIO3 | 1, 3, 5, 6 |
| 2 (people 5–8) | `i2c2-pi5` | GPIO4 / GPIO5 | 17, 7, 29, 9 |

The extra bus has no pull-up resistors on the Pi, but each board carries its own 10K pull-ups. This wiring follows the documentation and has not been tested.

## Software

### 1. WhatsApp link: wacli, not written by us

*Built 2026-12-21 in `whatsapp.py`. Tested against a stand-in and against the real program with no account linked; not yet against live WhatsApp.*

How it uses wacli 0.29.0:

- `sync --follow --max-reconnect 0` stays connected. We leave out `--download-media`, so nothing from strangers is ever downloaded; `boxd` fetches each approved person's audio itself.
- New messages are read once a second from wacli's own database, read-only. No webhook is needed for that, so none can be missed.
- `send voice` sends a real voice note (OGG/Opus) with length and waveform.
- `chats mark-read --receipts --through-message-id` marks only the messages he has played. Blue ticks still need confirming on a relative's phone.
- A `logged_out` event tells us when the box needs relinking, which is done on the settings page with a code.

It releases often and we read its database, so `boxd` refuses any other version. Upgrade deliberately: run the tests against the new one first.

### 2. `boxd`: the main program

| Module | Job |
|---|---|
| `controller` | Decides what each press does (rules below). Pure logic, fully tested. |
| `sim` | On-screen buttons and fake relatives, so everything runs on the Mac. Real buttons and lights come in milestone 4. |
| `audio` | Records, detects speech and silence, plays, plays chimes, converts formats. |
| `transport` | What a link to relatives must do. `whatsapp` is the real one, through wacli. |
| `box` | Puts the pieces together. |
| `__main__` | Starts the box on the Pi, with no screen. `launch` holds what it shares with `sim`. |
| `mailman` | Sends and receives in the background, retries when offline, ignores anyone not approved. |
| `store` | SQLite: people, inbox, outbox, settings. Survives power cuts. |
| `config` | Message length, messages per hour, quiet hours, volume. |
| `settings` | The settings page. |
| `archive` | Copies messages to Google Drive. |

Rules that matter for not losing or duplicating messages:

- **Recordings are saved to disk before sending.** Offline messages wait in the outbox. One stuck message never holds up the others.
- **Uncertain sends are not blindly repeated.** wacli lists a message only once WhatsApp confirms it, so its message list cannot settle a lost confirmation. It does note the message's ID just before sending. No ID means it never left, so send again. With an ID, wait up to 10 minutes for a delivery receipt, and send again only if none comes. If the relative's phone was off all that time, they could get it twice.
- **Match people by both WhatsApp identities.** WhatsApp uses a phone number and a hidden ID (LID). Voice notes from anyone we can't match are kept waiting and shown on the settings page, and play once a parent adds that person.

### 3. Settings page

*Built 2026-12-21.* On home Wi-Fi, with a password: people, button assignments, volume, quiet hours, limits, recent messages, linking, connection status. It is plain http, so it must never be opened to the internet.

### 4. Archive

Full-quality FLAC of his messages, relatives' as received, one folder per month. Uses `rclone copy --immutable`, which adds files and never changes or deletes any in the cloud, then `rclone check` before counting a message as archived. *Built 2026-12-21 and tested with a stand-in; still to run with real rclone and Google Drive.*

Nothing is deleted from the box yet. At 30 messages of 15 seconds a day, a 32 GB card lasts roughly three years.

### 5. Running unattended

*Start-up and install script built 2026-12-22 in `deploy/`. Installed and running on the Pi 5 the same day; sound and WhatsApp not tried there yet. Alerts not started.*

- systemd starts the box at boot without waiting for Wi-Fi. It restarts it after a crash, or if the box gives no sign of life for a minute.
- `deploy/install.sh` installs and updates over Wi-Fi from the Mac. It tests a new version before replacing the old one, and never touches messages or settings.
- The box runs under its own account, `boxd`, which can change its own data and nothing else on the Pi.
- It uses the USB mic and speaker, and finds them again if they are unplugged and put back. A message he could not hear because the speaker was missing stays waiting.
- Still to do: alert a parent if WhatsApp disconnects. The alert must not depend on the box's WhatsApp link.

## How a press behaves

| State | He presses a button | Result |
|---|---|---|
| Idle, light on | That person | Plays new messages, oldest first, then light off |
| Idle, light off | That person | Beep, light pulses, recording starts |
| Recording | Same button | Stops and sends |
| Recording | Any other button | Ignored |
| Recording | Nothing: quiet for ~3 s, or 60 s total | Stops and sends |
| Recording | He never spoke (6 s) | Discarded, nothing sent |
| Playing | Any button | Ignored, so mashing can't skip a message |
| Recording | Keeps holding ~2 s without talking | Drops the recording and replays that person's last message |
| Quiet hours | Any button | Nothing: no sound, no light. Messages wait for morning |
| Over 30 messages in an hour | An unlit button | A low "no" tone |

Two of the proposal's open questions are settled here as defaults: **press, not hold, to record** (holding while talking is hard at 2–3), and **hold to replay**. Both are easy to change after watching him use it.

## Order of work

| # | Milestone | Needs | Done when |
|---|---|---|---|
| 1 | **Box in software, on the Mac.** `boxd` with on-screen buttons, the Mac's mic and speaker, and fake relatives. *Built 2026-12-21; still to try with a real voice* | Nothing | Every row in the table above works and is tested |
| 2 | **Real WhatsApp, from the Mac.** *Software built 2026-12-21; the live test waits for the SIM, ordered the same day* | Box number on the spare phone; Arpit's own WhatsApp plays the relative | Voice notes go both ways; ticks, identity matching and offline catch-up checked |
| 3 | **Move to the Pi 5.** *Installed and running 2026-12-22; pulled power, lost Wi-Fi and sound still to test* | Pi, SD card, supply; then USB mic and speaker | Starts on boot and recovers from pulled power and lost Wi-Fi |
| 4 | **One real button** | 1 board, 1 button, cables | Press works, and the light is bright enough. Then buy the rest |
| 5 | **Archive, settings page, alerts.** *Archive and settings page built 2026-12-21; alerts not started* | Google Drive sign-in | Set up entirely from a phone browser |
| 6 | **Case and full set of buttons** | Remaining parts, box | Screwed shut, no reachable small parts, temperature OK |
| 7 | **Trial with two relatives, then everyone** | – | A week with no lost messages |

Live checks for milestone 2: linking by code; a voice note each way that shows as a voice note; grey ticks on arrival and blue ones only after he listens; the hidden ID matched to the right person; Wi-Fi off and on in both directions; a relative the box has never heard from first.

Milestone 2 is the one that could sink the project, so buy nothing beyond the number until it passes. The one exception is a microSD card: with it the Pi install can be tried now, using the pretend mic and speaker.

## Shopping list

**Now**
- ~~Prepaid US line or eSIM for the box's number.~~ Ordered 2026-12-21. It must pass WhatsApp verification; never use a family member's number.
- 32 GB microSD card, if there isn't one. The power supply is on hand; check its label says 5V/5A (27W)

**After milestone 2**
- USB mic and USB speaker that work at 48 kHz, as most do
- [4-button board](https://www.adafruit.com/product/5296), $9.95. Out of stock at Adafruit on Dec 21; its page links to DigiKey
- One [60 mm LED button](https://www.adafruit.com/product/1190), $5.95, in stock
- [Quick-connect button cables](https://www.adafruit.com/product/3838), and one STEMMA QT to female-socket cable per board

**After milestone 4**
- Remaining buttons, second board (only for more than 4 people), active cooler, case

## Main risks

- **WhatsApp bans the number.** wacli is unofficial. Each relative messages the box first, volume stays low, and `transport` is replaceable so Telegram remains a fallback.
- **Silence detection in a noisy house.** A TV may keep recordings running. The 60 s cap limits it; tune with real recordings.
- **Box is logged out if the spare phone sits unused.** Open WhatsApp on it weekly.
- **Linking may fail if WhatsApp asks for a passkey.** wacli cannot do that step yet, so don't add a passkey to the box's WhatsApp account.

## Still to decide

| Decision | Needed by |
|---|---|
| How many people at launch (4 or fewer needs only one board) | Milestone 6 |
| Wooden or 3D-printed case | Milestone 6 |
