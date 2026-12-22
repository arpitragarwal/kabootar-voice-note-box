# Kabootar

Kabootar (Hindi for "pigeon") is a toddler's voice-note box: photo buttons that send and play WhatsApp voice notes. See [PLAN.md](PLAN.md).

Try it on a Mac with its own mic and speaker, then open http://localhost:8737:

    .venv/bin/python -m boxd.sim

First-time setup:

    python3 -m venv .venv && .venv/bin/pip install -e '.[dev]'

Tests:

    .venv/bin/pytest

Recordings stay in `sim-data/`; delete that folder to start over.
