"""The box with no screen, as systemd runs it on the Pi."""
import http.client
import json
import os
import re
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

from boxd import whatsapp
from boxd.store import Store

DEPLOY = Path(__file__).parent.parent / "deploy"
FAKE = Path(__file__).with_name("fake_wacli.py")


@pytest.fixture
def boxd(tmp_path):
    """Runs `python -m boxd`, with a stand-in for wacli."""
    wacli = tmp_path / "wacli"
    wacli.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{FAKE}" "$@"\n')
    wacli.chmod(0o755)
    running = []

    def start(*args, **env):
        running.append(subprocess.Popen(
            [sys.executable, "-m", "boxd", "--data", "data", "--wacli", str(wacli), *args],
            cwd=tmp_path, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            env={**{k: v for k, v in os.environ.items() if not k.startswith("KABOOTAR_")}, **env}))
        return running[-1]

    def run(*args, **env):
        p = start(*args, **env)
        out, err = p.communicate(timeout=30)
        return p.returncode, out, err

    start.run = run
    yield start
    for p in running:
        if p.poll() is None:
            p.kill()
            p.communicate()


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def ask(port, method, path, body=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    c.request(method, path, body and json.dumps(body), {"Content-Type": "application/json"})
    r = c.getresponse()
    data = r.read()
    c.close()
    return r.status, data


def test_the_password_is_shown_only_when_asked_for(boxd):
    code, out, err = boxd.run(KABOOTAR_SILENT="yes")
    assert code and "no settings password yet" in err and "Traceback" not in err
    first = boxd.run("--first-password")[1]
    assert re.search(r"once: \w{4}-\w{4}-\w{4}$", first.strip())
    assert boxd.run("--first-password") == (0, "", "")
    assert "shown only this once" in boxd.run("--new-password")[1] != first


def test_runs_under_systemd_and_sends(boxd, tmp_path, monkeypatch):
    boxd.run("--first-password")
    store = Store(tmp_path / "data" / "box.db")
    store.save_setting("config", {"quiet_enabled": False})
    store.add_person("Gran", 0, "+15550100001")
    wa = tmp_path / "data" / "wacli"
    wa.mkdir()
    (wa / "linked").touch()
    monkeypatch.chdir(tmp_path)          # socket paths must be short
    buttons, page = free_port(), free_port()
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as systemd:
        systemd.bind("notify")
        systemd.settimeout(20)
        box = boxd(f"--button-port={buttons}", f"--settings-port={page}",
                   NOTIFY_SOCKET="notify", KABOOTAR_SILENT="yes")
        assert [systemd.recv(99), systemd.recv(99)] == [b"READY=1", b"WATCHDOG=1"]
    assert ask(page, "GET", "/")[0] == 200 and ask(page, "GET", "/api/state")[0] == 401

    assert ask(buttons, "POST", "/press", {"slot": 0})[0] == 200
    time.sleep(2.5)                      # he "talks" as soon as it records
    assert ask(buttons, "POST", "/release", {"slot": 0})[0] == 200
    end = time.monotonic() + 25
    while not [r for r in store.outbox() if r["status"] == "sent"]:
        assert time.monotonic() < end and box.poll() is None, store.outbox()
        time.sleep(0.1)

    box.terminate()
    out, err = box.communicate(timeout=30)
    assert box.returncode == 0 and "Traceback" not in err and "password" not in out
    assert not (tmp_path / "data" / "wacli.pid").exists()


def test_check(boxd, tmp_path):
    code, out, _ = boxd.run("--check", KABOOTAR_SILENT="yes")
    assert code == 0 and "FAILED" not in out and f"wacli {whatsapp.VERSION}" in out
    # A mic that is not there is reported, but does not stop an install.
    code, out, _ = boxd.run("--check", KABOOTAR_MIC="no such mic")
    assert code == 0 and re.search(r'missing +mic: no microphone with "no such mic"', out)
    (tmp_path / "wacli").write_text("#!/bin/sh\necho wacli 0.28.0\n")
    code, out, _ = boxd.run("--check", KABOOTAR_SILENT="yes")
    assert code == 1 and "found 0.28.0" in out
    assert not (tmp_path / "data").exists()


def test_sound_test(capsys):
    from boxd.__main__ import sound_test
    from boxd.audio import SilentAudio, _tones
    now = [0.0]
    def sleep(s):
        now[0] += s
    audio = SilentAudio(lambda: now[0])
    assert not sound_test(audio, lambda: now[0], sleep)
    assert "PROBLEM: too quiet" in capsys.readouterr().out
    audio.mic = _tones((300, 3.0))
    assert sound_test(audio, lambda: now[0], sleep)
    assert "GOOD: the mic heard you (loudest sound 25%" in capsys.readouterr().out
    assert audio.log[-2:] == ["new", "test.flac"]
    def unplugged(path):
        raise OSError("gone")
    audio.start_recording = unplugged
    assert not sound_test(audio, lambda: now[0], sleep)
    assert "The mic does not work: gone" in capsys.readouterr().out


def test_the_install_script_matches_the_code():
    script = (DEPLOY / "on-pi.sh").read_text()
    assert re.search(r"^wacli=(\S+)", script, re.M)[1] == whatsapp.VERSION
    from boxd.__main__ import parse
    options = re.findall(r"^#(KABOOTAR_\w+)=", (DEPLOY / "kabootar.env").read_text(), re.M)
    assert options and all(hasattr(parse(["--data", "x"]), o[9:].lower()) for o in options)
