# Kabootar: a WhatsApp photo-button box

Dec 21, 2026 · Arpit · Exported from the [Claude Doc](https://claude.ai/artifact/CSUD2o2rJ1XcDqt6mc3vBu)

## Summary

We will build Kabootar (Hindi for “pigeon”), a screen-free box with one photo button per family member, so a 2–3-year-old can send and hear WhatsApp voice notes on his own. Relatives in the US and India keep using ordinary WhatsApp: the box has its own WhatsApp number and shows up for them as a normal contact. Every voice note is also saved permanently to a cloud folder.

It runs on a Raspberry Pi with plug-in buttons, a USB microphone and a speaker, with no soldering. The software is ours, built on an open-source WhatsApp client. Parts cost about $170–215 for eight people.

## What it enables

He can message any of up to eight people by himself and hear their replies, with no screen, no reading and no parent’s phone. Relatives need nothing new, and parents keep control of who can reach him.

### For him

- **Talk to one person:** press Grandma’s photo button and talk. Recording stops by itself when he goes quiet, or after about a minute, and a sound confirms it was sent.
- **See who wrote:** a person’s button lights up when they send him a voice note, and a short chime plays as it arrives.
- **Listen:** press the lit button to hear that person’s new messages, oldest first.
- **Reply:** once the light is off, the same button records a reply to that person.
- **Nothing to lose or misuse:** buttons are fixed to the box. There are no cards, menus, apps or typing.

### For relatives

- **Plain WhatsApp:** no new app or account, the same in the US and India.
- **One chat each:** each relative has a one-to-one chat with the box’s contact. His messages arrive there as ordinary voice notes.
- **Reply any time:** they answer with a voice note, and it waits on the box until he plays it.
- **Listened ticks (planned):** read receipts once he has played a message. To confirm in testing.

### For parents

- **Approved people only:** messages from anyone else are ignored.
- **Full visibility:** every chat lives in the box’s WhatsApp account on the spare Android phone, so you can see and hear everything.
- **Quiet hours:** no chimes or lights at night. Messages wait for the morning.
- **Settings page:** on the home network, add people, assign buttons and photos, and set volume, quiet hours and message length.
- **Limits:** caps on message length and messages per hour, so button-mashing doesn’t flood anyone.
- **Permanent archive:** every voice note is copied to a cloud folder you own, one folder per month, with the date and person in each file name. His messages are saved at full quality, from before WhatsApp compresses them; relatives’ are saved as they arrive. Files are only ever added, and the box keeps each one until its upload is confirmed.
- **Private:** recordings live only on the box, in WhatsApp and in your cloud folder.

### Not included

- Live calls, video or a screen.
- Photos or text from relatives, at first. Reading text aloud could come later.
- Working without home Wi-Fi and power. It is not an emergency phone.

## How it works

![How the box connects: the box joins WhatsApp on its own number, held by a spare Android phone; relatives use ordinary WhatsApp; every voice note is copied to a cloud folder](images/how-the-box-connects.svg)

The box is a linked device of its own WhatsApp number, which lives on the spare Android phone. Relatives see an ordinary contact and reply with voice notes. Parents manage people, buttons and quiet hours from a settings page on the home network. The box also copies every voice note to a cloud folder, where it is kept for good.

## What it needs

About $170–215 in parts for eight buttons, the spare Android phone, and a separate US phone number for the box’s WhatsApp account. Prices were checked between Nov 24 and Dec 21, 2026; stock changes often.

| Part | What it does | Approx. cost (USD) | Notes |
| --- | --- | --- | --- |
| [Raspberry Pi 4, 1 GB](https://www.pishop.us/product/raspberry-pi-4-model-b-1gb/) | Runs the box software | 35 | In stock at PiShop |
| Pi power supply and 32 GB microSD card | Power and storage | 20 | [Official supply](https://www.adafruit.com/product/4298) $8.74 |
| USB microphone | Records him | 6–25 |  |
| USB speaker | Plays messages and chimes | 12–20 |  |
| [60 mm LED arcade buttons](https://www.adafruit.com/product/1190), 8 | One photo button per person, lit when they write | 48 | $5.95 each |
| [4-button controller boards](https://www.adafruit.com/product/5296), 2 | Read the buttons and drive their lights over plug-in cables | 20 | $9.95 each; out of stock at Adafruit on Dec 21 |
| [Plug-in button cables](https://www.adafruit.com/product/3838), 2 packs of 10 | Connect each button’s switch and light, no soldering | 10 | Two cable pairs per button |
| Board-to-Pi cable or adapter | Connects the boards to the Pi | 3–7 | The second board needs one tiny trace cut with a hobby knife, or a [$6.95 adapter](https://www.adafruit.com/product/5626) |
| Sturdy wooden or plastic case | Holds everything, toddler-proof | 15–30 | Estimate |
| Printed photos | One beside each button | — | Laminated |

Services and other needs:

- **WhatsApp:** free.
- **Cloud folder:** Google Drive, Dropbox or OneDrive, for the archive. By our estimate it grows about 11 GB a year at full quality, so plan on paid storage once the free tier fills.
- **A separate US phone number:** a cheap prepaid line or eSIM that passes WhatsApp verification. Cost not yet confirmed.
- **The spare Android phone:** holds the box’s WhatsApp account. WhatsApp can log the box out if this phone goes unused: 14 days in 2023 launch coverage, 30 days of inactivity on its current help page. Opening it weekly covers both.
- **Home Wi-Fi.**
- **Time:** roughly a weekend to assemble, and a couple of weeks for a first version of the software. Both are estimates.

## Options we considered

Only the photo-button box on WhatsApp meets every need: WhatsApp for family in two countries, a toddler choosing individual people, and availability in the US today. Products and prices are as checked between Nov 24 and Dec 21, 2026.

### Devices and build routes

| Option | Family uses | Toddler picks a person | Fits age 2–3 | US availability and cost | Ruled out because |
| --- | --- | --- | --- | --- | --- |
| **Photo-button box on WhatsApp (chosen)** | WhatsApp | One press on a photo button; lights show who wrote | Yes | Build now; about $170–215 plus a phone line | Chosen. We write the software |
| [Button Box](https://github.com/button-box/button-box) DIY | WhatsApp | Tap a person’s card, then press the big button | “From about 2”; its cards are marked for ages 3+ | Build now; about $150 plus extras | Loose cards and an extra step; alpha software; no handset or per-person lights |
| [Button Box kit](https://button.box/kit) | WhatsApp | Cards | “From about 2” | Not shipping to the US; €99, Europe first | Not available here |
| [Button Box tablet mode](https://button.box/ipad) | WhatsApp | On a screen | Has a screen | Free, now | A screen; good for a trial only |
| Photo-button box on Telegram | Telegram | Photo buttons | Yes | Build now; similar cost | Family prefers WhatsApp |
| [Raspberry Time](https://github.com/ekremcet/raspberrytime) app on a spare phone | Telegram | On a screen | Has a screen | Free | Screen, Telegram, and a new project with no license |
| [LittleVoice](https://www.getlittlevoice.com/) | WhatsApp, on a paid plan | Says a spoken nickname | Ages 5–12 | Preorder; $129.99 plus $7.99 a month | WhatsApp contacts limited to the US and Canada at first |
| [Tin Can](https://tincan.kids/products/tin-can) | Phone calls | Speed dial | No stated age | $100 plus $9.99 a month | Live calls and voicemail, not voice notes |
| [Gramo](https://hellogramo.com/) | Its own app | Cannot pick; goes to the whole group | No stated age | Not on sale; $130 planned | No messages to one person |
| [Karri Messenger 2](https://karri.io/) | Its own app | Moves between chats on the device | Ages 4–12+ | No US shipping listed; sold out | Age and availability |
| [Kid phone](https://github.com/AllanBinder/kid-phone) (Hackaday build) | Phone calls; recordings by email | Photo buttons | Yes | Build; $30–50 plus calling costs | Cannot receive messages; one solder joint |

### How the box connects to WhatsApp

| Route | How it works | Verdict |
| --- | --- | --- |
| **Unofficial client, [wacli](https://github.com/openclaw/wacli) (chosen)** | The box links to its own WhatsApp number, the way WhatsApp Web does | Sends and receives voice notes in one-to-one chats. WhatsApp can ban accounts that use it |
| Official WhatsApp Cloud API | Meta’s business messaging service | Ruled out: [its terms](https://www.whatsapp.com/legal/WhatsApp-Terms-for-WhatsApp-Business-Platform) forbid personal use, and free-form messages are only allowed within 24 hours of the person’s last message |
| Button Box’s hosted service | Button Box’s servers handle WhatsApp for the tablet mode and kit | Easiest, but how it connects to WhatsApp and how long it keeps audio are not published |
| Telegram Bot API | Telegram’s official, free bot service | Reliable and allowed, but the family prefers WhatsApp, and India blocked Telegram for about a week in June 2026 |

## Why this design

Six requirements, applied in order, leave one option standing. The cost is that we write and maintain the software ourselves.

1. **Family uses WhatsApp.** Rules out the Telegram builds, Gramo, Karri, Tin Can and the kid phone.
2. **We are in the US, with family in the US and India.** Rules out the Button Box kit, which ships to Europe first, and LittleVoice, whose WhatsApp feature covers US and Canadian contacts only at first.
3. **He is 2–3 years old.** Rules out LittleVoice (5–12) and Karri (4–12+), and favours big buttons over screens and reading.
4. **He messages individuals, not one family group.** A photo button per person beats Button Box’s cards: one press instead of find, tap and press; a light shows who wrote; nothing to lose.
5. **No soldering.** Plug-in controller boards and cables; a Raspberry Pi rather than builds that need a solder joint.
6. **The official WhatsApp API is not allowed for personal use.** The box uses an unofficial client on its own number, with the safeguards under Risks.

## Risks and open questions

The biggest risk is WhatsApp banning the box’s number for using an unofficial client. We limit the damage by never linking a personal number and keeping Telegram as a fallback.

| Risk | What happens | How we reduce it |
| --- | --- | --- |
| WhatsApp bans the box’s number | The box stops sending and receiving; the number may be lost | A dedicated number only, never a family member’s. Each relative messages the box first and saves it as a contact. Low volume and per-hour limits. Telegram as a fallback |
| The box gets logged out | WhatsApp can sign out linked devices after inactivity: 14 days in 2023 coverage, 30 days on its current help page | Open the spare phone weekly. The box alerts a parent when it is disconnected (planned) |
| Bugs in our software | Missed or stuck messages | Trial with two relatives before he uses it; a status light and parent alerts |
| Parts out of stock | Delays | The 4-button board was out at Adafruit on Dec 21; other sellers carry Adafruit parts |
| Toddler wear and tear | Broken buttons or pulled cables | A screwed-shut case, cables held in place inside, no small parts |
| Wi-Fi or power drops | Messages pause | WhatsApp normally delivers waiting messages when the box reconnects |
| Dim button lights | Hard to see who wrote | The 60 mm buttons’ lights are rated up to 12 V and run at 5 V here; check the first one before buying all eight |

Open questions:

- How many people to start with: five, or all eight?
- Speaker and microphone, or a phone handset? A handset has not been tested.
- How he replays an old message, and whether a press or a hold starts recording.
- Which phone line or eSIM to use for the box’s number.
- Which cloud service to use for the archive: Google Drive, Dropbox or OneDrive.
- Whether relatives’ text messages should be read aloud.
- Wooden box or a 3D-printed case.

## Next steps

The first step costs nothing: try Button Box’s free tablet mode to see how he handles picking people. Nothing is bought until the WhatsApp link has been tested.

- [ ] Try Button Box tablet mode on the spare phone and watch how he picks people.
- [ ] Get a separate US number and register WhatsApp with it on the spare phone.
- [ ] Pick the cloud service and create the archive folder.
- [ ] Ask each relative to save the number and send it a first message.
- [ ] Link the box software to that number from a computer and test sending and receiving voice notes.
- [ ] Order the parts.
- [ ] Write the software and assemble the box.
- [ ] Trial with two relatives, then add the rest.

## Sources

- [Button Box](https://button.box/), its [kit](https://button.box/kit), [tablet mode](https://button.box/ipad), [DIY guide](https://button.box/diy) and [code](https://github.com/button-box/button-box)
- [wacli](https://github.com/openclaw/wacli), the open-source WhatsApp client
- [LittleVoice FAQ](https://www.getlittlevoice.com/faq)
- [Tin Can](https://tincan.kids/products/tin-can) and [NBC Select’s Tin Can review](https://www.nbcnews.com/select/shopping/tin-can-kids-phone-review-rcna610451)
- [Gramo](https://hellogramo.com/)
- [Karri plans](https://karri.io/pages/plans)
- [Raspberry Time](https://github.com/ekremcet/raspberrytime) and its [Android version](https://github.com/ekremcet/raspberrytime/blob/main/android/README.md)
- [Kid phone code](https://github.com/AllanBinder/kid-phone) and [Hackaday project page](https://hackaday.io/project/207248-toddler-phone-that-calls-grandma)
- [WhatsApp Business Platform terms](https://www.whatsapp.com/legal/WhatsApp-Terms-for-WhatsApp-Business-Platform), [Cloud API pricing](https://developers.facebook.com/documentation/business-messaging/whatsapp/pricing) and [groups](https://developers.facebook.com/documentation/business-messaging/whatsapp/groups)
- [WhatsApp guidance on automated messaging](https://faq.whatsapp.com/361005896189245)
- [WhatsApp help: about linked devices](https://faq.whatsapp.com/378279804439436) and [Engadget on the 2023 launch](https://www.engadget.com/whatsapp-now-lets-you-use-your-account-on-multiple-phones-163158921.html)
- [OONI report on India’s Telegram block, June 16–22, 2026](https://explorer.ooni.org/findings/321816829100)
- [Telegram Bot API](https://core.telegram.org/bots/api) and [bots FAQ](https://core.telegram.org/bots/faq)
- [Adafruit 4-button board guide](https://learn.adafruit.com/adafruit-led-arcade-button-qt)
