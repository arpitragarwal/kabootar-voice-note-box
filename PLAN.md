# Kabootar: build plan

2026-12-21. Based on the [proposal doc](https://claude.ai/artifact/CSUD2o2rJ1XcDqt6mc3vBu), changed to use the Raspberry Pi 5 already on hand.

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
| Heat | It will sit in a closed box, so plan for vents and probably the active cooler. Measure before sealing. |

Button board wiring (3.3 V, no solder, STEMMA QT to female-socket cables):

| Board | Bus | Data / clock | Header pins (3.3V, data, clock, ground) |
|---|---|---|---|
| 1 (people 1–4) | `i2c1` | GPIO2 / GPIO3 | 1, 3, 5, 6 |
| 2 (people 5–8) | `i2c2-pi5` | GPIO4 / GPIO5 | 17, 7, 29, 9 |

The extra bus has no pull-up resistors on the Pi, but each board carries its own 10K pull-ups. This wiring follows the documentation and has not been tested.

## Software

### 1. WhatsApp link: wacli, not written by us

Version 0.29.0 has what we need, according to its docs:

- `sync --follow --download-media --max-reconnect 0` stays connected and downloads audio.
- `send voice` sends a real voice note (OGG/Opus) with length and waveform.
- `chats mark-read --receipts --through-message-id` marks only the messages he has played. Blue ticks still need confirming on a relative's phone.
- A `logged_out` event tells us when the box needs relinking.

It releases often, so we pin one version and upgrade deliberately.

### 2. `boxd`: the main program

| Module | Job |
|---|---|
| `controller` | Decides what each press does (rules below). Pure logic, fully tested. |
| `sim` | On-screen buttons and fake relatives, so everything runs on the Mac. Real buttons and lights come in milestone 4. |
| `audio` | Records, detects speech and silence, plays, plays chimes, converts formats. |
| `transport` | Talks to wacli. Has a fake version for tests. |
| `mailman` | Sends and receives in the background, retries when offline, ignores anyone not approved. |
| `store` | SQLite: people, inbox, outbox. Survives power cuts. |
| `config` | Message length, messages per hour, quiet hours, volume. |

Rules that matter for not losing or duplicating messages:

- **Webhooks are only a hint.** wacli does not retry failed ones, so `boxd` also checks wacli's message list regularly and at startup.
- **Recordings are saved to disk before sending.** Offline messages wait in the outbox.
- **Uncertain sends are not blindly repeated.** If we can't tell whether it went, check the message list first.
- **Match people by both WhatsApp identities.** WhatsApp uses a phone number and a hidden ID (LID); matching on number alone could ignore a real relative.

### 3. Settings page

On home Wi-Fi, with a password: people, button assignments, volume, quiet hours, limits, recent messages, connection status.

### 4. Archive

Full-quality FLAC of his messages, relatives' as received, one folder per month. Uses `rclone copy`, which adds files and never deletes from the cloud. Local copies go only after the upload is verified.

### 5. Running unattended

Starts on boot, restarts after a crash, and alerts a parent if WhatsApp disconnects. The alert must not depend on the box's WhatsApp link.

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
| 2 | **Real WhatsApp, from the Mac** | Box number on the spare phone; Arpit's own WhatsApp plays the relative | Voice notes go both ways; ticks, identity matching and offline catch-up checked |
| 3 | **Move to the Pi 5** | Pi, SD card, supply, USB mic and speaker | Starts on boot and recovers from pulled power and lost Wi-Fi |
| 4 | **One real button** | 1 board, 1 button, cables | Press works, and the light is bright enough. Then buy the rest |
| 5 | **Archive, settings page, alerts** | Google Drive sign-in | Set up entirely from a phone browser |
| 6 | **Case and full set of buttons** | Remaining parts, box | Screwed shut, no reachable small parts, temperature OK |
| 7 | **Trial with two relatives, then everyone** | – | A week with no lost messages |

Milestone 2 is the one that could sink the project, so buy nothing beyond the number until it passes.

## Shopping list

**Now**
- Prepaid US line or eSIM for the box's number. It must pass WhatsApp verification; never use a family member's number.

**After milestone 2**
- 32 GB microSD card, if there isn't one. The power supply is on hand; check its label says 5V/5A (27W)
- USB mic and USB speaker
- [4-button board](https://www.adafruit.com/product/5296), $9.95. Out of stock at Adafruit on Dec 21; its page links to DigiKey
- One [60 mm LED button](https://www.adafruit.com/product/1190), $5.95, in stock
- [Quick-connect button cables](https://www.adafruit.com/product/3838), and one STEMMA QT to female-socket cable per board

**After milestone 4**
- Remaining buttons, second board (only for more than 4 people), active cooler, case

## Main risks

- **WhatsApp bans the number.** wacli is unofficial. Each relative messages the box first, volume stays low, and `transport` is replaceable so Telegram remains a fallback.
- **Silence detection in a noisy house.** A TV may keep recordings running. The 60 s cap limits it; tune with real recordings.
- **Box is logged out if the spare phone sits unused.** Open WhatsApp on it weekly.

## Still to decide

| Decision | Needed by |
|---|---|
| Phone line for the box's number | Milestone 2 |
| How many people at launch (4 or fewer needs only one board) | Milestone 6 |
| Wooden or 3D-printed case | Milestone 6 |
