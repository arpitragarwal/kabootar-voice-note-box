# How Kabootar works

Kabootar (Hindi for "pigeon") lets a toddler swap voice notes with family, with no phone or screen. It's a box with one photo button per relative. Relatives just use WhatsApp.

![Hold to talk: hold Grandma's button, talk, let go, and a WhatsApp voice note arrives on her phone. Tap to listen: Grandma replies, her button lights up, a tap plays the message, and the light goes out](docs/images/voice-note.svg)

To build or run one, see the [README](README.md).

## What a press does

| | Tap | Hold |
|---|---|---|
| **Light on** | Plays the new messages | Records |
| **Light off** | Replays the last message | Records |
| **Message playing** | Nothing | Stops it and records |
| **Quiet hours** | Nothing | Nothing |

A tap never records, so mashing the buttons sends nothing. Neither does holding one without talking.

## How it fits together

![On the Raspberry Pi, systemd starts boxd, which uses the buttons, mic and speaker, serves the settings page, saves to a data folder, and runs wacli for WhatsApp and rclone for Google Drive](docs/images/system.svg)

`boxd` is this project's own code; [wacli](https://wacli.sh) and [rclone](https://rclone.org) are existing programs. The box has its own WhatsApp number on a spare phone, and the Pi links to it the way WhatsApp Web does.

![Inside boxd, the button loop, settings page, mailman and archive run side by side and exchange work through the store. The mailman reaches wacli through the WhatsApp link](docs/images/inside-boxd.svg)

Each part leaves its work in the store for the next, so a slow connection never holds up a button.

## When something goes wrong

| If | Then |
|---|---|
| A hand slips off the button | Pressing again within a second continues the recording |
| The Wi-Fi drops | Recordings wait, and go out when it's back |
| The plug is pulled | The box restarts with the power, and saved messages are still there |
| The program crashes or freezes | It restarts by itself, within about a minute |
| The speaker is unplugged | New messages wait, with their lights on |
| A message may not have arrived | The box looks for a delivery receipt before sending it again |

## For parents

![The settings page on a phone: a log of every voice note, the list of people, and settings for volume, quiet hours and limits](docs/images/settings.png)

The settings page opens in any browser on the home Wi-Fi. Listening there doesn't mark a message as heard.

## Safety and privacy

- **Strangers can't get through.** Only people a parent has added can reach the box.
- **The settings page stays at home.** It has a password but no encryption, so never open it to the internet.
- **Recordings are kept on the Pi,** and in your own Google Drive if you turn that on.
- **wacli is unofficial.** WhatsApp could block the box's number, so never use a family member's.
