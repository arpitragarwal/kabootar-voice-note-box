# How Kabootar works

Kabootar is a box with one photo button per relative, for a 2–3-year-old. He holds a button and talks, and that relative gets a WhatsApp voice note. When they reply, their button lights up and he taps it to listen. Relatives just use WhatsApp.

This page describes what is built as of December 22, 2026. The software runs on the Raspberry Pi, linked to real WhatsApp. Sound goes through a USB handset. The first physical button works; its light isn't switched by the box yet. [What's left](#whats-left) has the full list.

To install or run it, see the [README](README.md).

## The big picture

![The whole system. On the Raspberry Pi, systemd starts boxd, which uses the mic, speaker and buttons, serves the settings page, saves to a data folder, and runs wacli for WhatsApp and rclone for Google Drive](docs/images/system.svg)

Three programs do the work on the Pi:

- **`boxd`** is ours, written in Python. It decides what each press does, records and plays sound, keeps track of every message, and serves the settings page.
- **[wacli](https://wacli.sh)** is an existing, unofficial WhatsApp program. It stays connected to WhatsApp and does the sending and receiving.
- **[rclone](https://rclone.org)** is an existing program for copying files to cloud storage. It runs briefly every 10 minutes, once the archive is turned on.

A fourth, **systemd**, comes with the Pi's operating system. It starts `boxd` and keeps it running.

The box has its own WhatsApp number, which lives on a spare Android phone. The Pi is a linked device of that account, the way WhatsApp Web is. The phone doesn't have to be nearby, but WhatsApp must be opened on it now and then or the link expires.

### How the pieces talk

| Between | How | What passes |
|---|---|---|
| Buttons and `boxd` | Wires to the Pi's own pins. There are also on-screen buttons, on a web page on port 8737 that only the Pi itself can open. A Mac reaches it through an SSH tunnel | Which button went down or up, and which lights are on |
| Mic, speaker and `boxd` | USB | Sound |
| Parent's browser and `boxd` | A web page on port 8780, on the home Wi-Fi, with a password | Every voice note, people, settings, WhatsApp linking |
| `boxd` to wacli | Starts one wacli that stays connected, and runs a short wacli command for each send, download and blue tick | Voice notes and who they go to |
| wacli to `boxd` | Three ways: status lines as they happen, wacli's own database (which `boxd` only reads), and signed calls to a port that only the Pi can reach | Connection status, new messages, delivery receipts |
| wacli and WhatsApp | The internet, end-to-end encrypted | Voice notes, receipts |
| `boxd` to rclone | Runs it | Files to copy |
| systemd and `boxd` | Start and stop signals one way, "still alive" messages the other | Whether the box is healthy |
| Mac to Pi | SSH | New versions of the code |

## How it's run

### On the Pi

Nobody logs in and there's no window. When the Pi gets power, systemd starts `boxd`, and `boxd` starts wacli. It doesn't wait for Wi-Fi, so he can play and record without it.

| If this happens | Then |
|---|---|
| `boxd` crashes | systemd starts it again after 5 seconds |
| `boxd` freezes | It normally reports in every 10 seconds. After a minute of silence, systemd restarts it |
| The plug is pulled | It starts again with the power. Saved messages are still there |
| Wi-Fi drops | Recordings wait and go out when it's back |
| wacli stops | `boxd` starts it again |

Everything has a fixed place on the Pi:

| Place | What's there |
|---|---|
| `/opt/kabootar` | The code, its Python packages and wacli |
| `/var/lib/kabootar` | The data: messages, people, settings and WhatsApp keys. Updates never touch it |
| `/etc/kabootar.env` | Options: archive destination, which mic and speaker to use |
| `/etc/systemd/system/kabootar.service` | Tells systemd how to run `boxd` |

`boxd` runs under its own account, also called `boxd`, which can change its data folder and nothing else on the Pi. The one exception is the temporary earbuds mode, described in the [README](README.md), where it runs under the account signed in to the Pi's desktop.

### Installing and updating

One command on the Mac, `deploy/install.sh`, does both:

1. It copies the code to the Pi over SSH. Only the `boxd` and `deploy` folders go, never recordings or keys from the Mac.
2. On the Pi, it installs what's needed. wacli is downloaded once and must match a known checksum. It also turns off Wi-Fi power saving, which can keep phones from reaching the settings page. With `--lock-wifi`, it also keeps the Pi on one Wi-Fi access point.
3. It tests the new version next to the running one. If a part fails, it stops there and the old version keeps running.
4. It swaps in the new version and starts it. The first time, it also shows the settings password.

### On the Mac

`python -m boxd.sim` runs the same `boxd` code with on-screen buttons, the Mac's own mic and speaker, and pretend relatives. That's how most of this was built and tested.

## Follow a voice note

### From him to Grandma

1. He holds Grandma's button, lit or not. After 0.7 seconds, the light pulses. As soon as the mic is ready, the box beeps and recording starts.
2. It never stops while he holds the button, up to 60 seconds. Letting go ends it a second later, however noisy the room is. If his hand only slipped, pressing again within that second carries on with the same recording. If he lets go before he has talked, it ends at once and nothing is sent.
3. The recording is saved to disk at full quality and joins the **outbox**. A chime plays, and a pigeon flies off. From here on, a power cut can't lose it.
4. Within about a second, `boxd` trims the silence at the end, converts it to WhatsApp's voice-note format and hands it to wacli. The saved recording isn't trimmed.
5. WhatsApp confirms it, and the message is marked as sent.
6. If the archive is on, the full-quality recording is later copied to Google Drive.

The pigeon in step 3 means "saved and on its way", not "delivered".

### From Grandma to him

1. Grandma sends an ordinary voice note. wacli receives it and lists it in its database.
2. `boxd` checks that list every second and looks up the sender. If they aren't on the box, nothing is downloaded; they show up on the settings page instead.
3. For someone on the box, `boxd` downloads the sound, saves it, and adds it to the **inbox**.
4. Grandma's button lights up and a pigeon coos. If he is talking or listening, the coo waits until he's done. After a coo, more messages within 30 seconds only light their buttons. During quiet hours, there's no light or sound until morning.
5. He taps the lit button. All her new messages play, oldest first, with a short pause and a soft ding between them. Then the light goes out.
6. `boxd` tells WhatsApp he has listened, so Grandma should see blue ticks.

## Inside boxd

![Inside boxd. The button loop, web pages, mailman and archive each run on their own and exchange work through the store. The mailman uses the WhatsApp link, which runs wacli](docs/images/inside-boxd.svg)

`boxd` is one program with several parts running side by side, so a slow upload never delays a button. They mostly don't call each other. Each writes its work to the **store**, a small database on disk, and the next part picks it up from there. That's also why pulling the plug is safe: whatever was waiting is still in the store.

### Buttons

[`controller.py`](boxd/controller.py) holds the rules for what a press does. It knows nothing about hardware, so every rule can be tested quickly.

A tap listens and a hold talks, whether or not the button is lit. Mashing is quick taps, and a tap never records.

| When | He | What happens |
|---|---|---|
| Light on | Taps that button | Plays their new messages with a ding between them, then the light goes out |
| Light off | Taps that button | Replays that person's last message, or a low "no" tone if there isn't one |
| Light on or off | Holds that button and talks | Beeps, records for as long as he holds, and sends a second after he lets go |
| Recording | Lets go before he has talked | A low "no" tone, and nothing is sent |
| Recording, within a second of letting go | Presses the same button | Carries on with the same recording, so a slip doesn't cut him off |
| Recording | Presses another button | Nothing |
| Playing | Taps any button | Nothing, so mashing can't skip a message |
| Playing | Holds any button | Stops the message and records. A new message stays new, with its light on |
| Quiet hours | Presses any button | Nothing |
| 30 recordings already in the past hour | Holds any button | A low "no" tone |

These are the starting values. Parents can change the times and limits on the settings page, except what counts as a hold (0.7 seconds).

[`buttons.py`](boxd/buttons.py) reads the real buttons and switches their lights. A press makes a button's contacts bounce for a few thousandths of a second, so it waits until they settle.

### Sound

[`audio.py`](boxd/audio.py) records and plays; [`speech.py`](boxd/speech.py) tells talking from quiet.

- **Hearing him talk:** it compares loudness with the room's background level over the last 3 seconds. A knock is too short to count as speech.
- **Trimming the end:** the quiet after his last word isn't sent. It finds his last sound by comparing the end with the quietest moment of the same recording, and keeps a second after it. If talking doesn't stand out clearly from the room, nothing is cut.
- **Finding the devices:** on the Pi it looks for a USB mic and speaker, and looks again if one is unplugged and put back.
- **If the speaker is missing:** the message stays waiting with its light on.
- **Pigeons:** the coo and the flapping are recordings, kept in [`boxd/sounds`](boxd/sounds). The other sounds are simple tones made in code.
- **Volume:** quiet messages are turned up, by at most four times, before the volume setting applies.

### Storage

[`store.py`](boxd/store.py) keeps four lists in one SQLite file, `box.db`: people, inbox, outbox and settings. The sound files sit in folders beside it. Each change is forced onto the disk before the box moves on. Nothing is deleted yet, including the messages of people who've been removed.

### Sending and receiving

[`mailman.py`](boxd/mailman.py) moves messages between the store and WhatsApp. One stuck message doesn't hold up the others. A message that fails is tried again after 30 seconds, then a minute, then two, up to an hour apart.

The hard case is a lost confirmation: the Wi-Fi drops just as a message goes out, and nobody knows if it arrived. Sending again could deliver it twice, and giving up could lose it. wacli writes down each message's ID just before sending, so `boxd` can work it out:

| What it finds | What that means | What it does |
|---|---|---|
| No ID | It never left | Sends it again |
| An ID and a delivery receipt | It arrived | Marks it as sent |
| An ID but no receipt after 10 minutes | It probably didn't arrive | Sends it again |

In the last case, a relative whose phone was off the whole time could get the message twice.

### WhatsApp link

[`whatsapp.py`](boxd/whatsapp.py) is the only file that knows about wacli. The rest of `boxd` sees a short list of actions, defined in [`transport.py`](boxd/transport.py), so WhatsApp could be swapped for something else without touching the rest.

- **Linking:** a parent enters the box's number on the settings page, gets a code, and types it into WhatsApp on the spare phone.
- **Two identities:** WhatsApp knows each person by phone number and by a hidden ID. `boxd` learns both, so a message under either one reaches the right button.
- **One exact version:** `boxd` reads wacli's database, whose layout can change, so it only accepts wacli 0.29.0.

### Settings page

[`settings.py`](boxd/settings.py) serves the page, and [`settings.html`](boxd/settings.html) is the page itself, made for a phone. It opens on the log of every voice note. Settings is one tap away, and People is inside it. Parents can:

- see every voice note both ways, for everyone or one person, back to the first
- listen to any of them. This changes nothing on the box: his light stays on, and the sender gets no blue ticks
- see what he hasn't heard yet
- see what didn't send, and try it again
- add, change and remove people, and choose their buttons
- add someone who has written but isn't on the box yet
- set volume, quiet hours and recording limits
- link WhatsApp, and see whether it's connected
- change the password

### Archive

[`archive.py`](boxd/archive.py) copies his recordings at full quality and relatives' messages as they arrived, into one folder per month. It only adds files, and never changes or deletes any in the cloud. A message counts as archived only after rclone has compared the copy with the original.

## Safety and privacy

- **Who can reach him:** only people a parent has added.
- **Who can change settings:** anyone on the home Wi-Fi with the password. Five wrong guesses in a minute lock it for a while.
- **Keep the page at home:** it isn't encrypted, so port 8780 must never be opened to the internet.
- **What's private on the Pi:** the data folder holds his recordings and the box's WhatsApp keys. Whoever has those keys can act as the box on WhatsApp.
- **The biggest risk:** wacli is unofficial, so WhatsApp could block the box's number. That's why it has its own number, and never a family member's.

## What's left

**Built, but not yet tried for real**
- A voice note from someone who isn't on the box
- Lost Wi-Fi on the Pi. It worked on a Mac
- A pulled plug with messages waiting. The Pi has come back by itself after a pulled plug, but with none waiting
- The Google Drive archive

**Not built yet**
- A separate speaker for the chimes and pigeons, because one from the handset may not be heard across a room
- An alert to a parent if WhatsApp disconnects
- The case

## Where the code is

| File | Job |
|---|---|
| [`boxd/__main__.py`](boxd/__main__.py) | Starts the box on the Pi |
| [`boxd/sim.py`](boxd/sim.py) | Starts it on a Mac, with pretend relatives; also serves the on-screen buttons |
| [`boxd/launch.py`](boxd/launch.py) | Starting and stopping, shared by both |
| [`boxd/box.py`](boxd/box.py) | Puts the parts together and runs the button loop |
| [`boxd/config.py`](boxd/config.py) | The adjustable settings and their allowed ranges |
| [`deploy/`](deploy) | The install script and the systemd service |
| [`tests/`](tests) | Automatic tests, with stand-ins for WhatsApp, the sound devices and the cloud |

The parts covered under [Inside boxd](#inside-boxd) are linked there.
