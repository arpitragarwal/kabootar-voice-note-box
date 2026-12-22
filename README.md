# Kabootar

Kabootar (Hindi for "pigeon") is a toddler's voice-note box: photo buttons that send and play WhatsApp voice notes. See [PLAN.md](PLAN.md).

Try it on a Mac with its own mic and speaker, then open http://localhost:8737:

    .venv/bin/python -m boxd.sim

The settings page is at http://localhost:8780. Its password is printed in the terminal the first time.

With real WhatsApp (needs the box's own number on a phone, never a family member's):

    .venv/bin/python -m boxd.sim --whatsapp

Link it on the settings page. Add `--lan` to open that page from a phone on the same Wi-Fi, `--new-password` if you lose the password, and `--archive gdrive:Kabootar` to copy every message to Google Drive once [rclone](https://rclone.org) is installed and signed in.

First-time setup:

    python3 -m venv .venv && .venv/bin/pip install -e '.[dev]'

Tests:

    .venv/bin/pytest

WhatsApp goes through [wacli](https://wacli.sh) 0.29.0, exactly that version. On an Apple silicon Mac:

    mkdir -p .tools/wacli-0.29.0
    curl -LO https://github.com/openclaw/wacli/releases/download/v0.29.0/wacli_0.29.0_darwin_arm64.tar.gz
    echo "133f8b6491fa23158a98dc3fffd7e380041c00342b270e3f13e19a4379f40b8e  wacli_0.29.0_darwin_arm64.tar.gz" | shasum -c
    tar -xzf wacli_0.29.0_darwin_arm64.tar.gz -C .tools/wacli-0.29.0

Simulator recordings stay in `sim-data/`; delete that folder to start over. `whatsapp-data/` holds real messages and the box's WhatsApp keys, so keep it private.
