"""deploy/pi-wifi.sh, with stand-ins for the Pi's network tools."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parent.parent / "deploy" / "pi-wifi.sh"
NEAR, FAR = "C6:00:00:00:00:01", "C6:00:00:00:00:02"

TOOL = '''#!%s -S
import json, sys
from pathlib import Path
file = Path(__file__).with_name("state.json")
s = json.loads(file.read_text())
name, args = Path(sys.argv[0]).name, sys.argv[1:]
line = " ".join([name, *args])
code = 0
if name == "iw":
    print(f"Connected to {s['ap'].lower()} (on wlan0)" if s["ap"] else "Not connected.")
elif name == "ip":
    print("default via 10.0.0.1 dev wlan0 proto dhcp" if s["ap"] else "")
elif name == "ping":
    code = 0 if s["ap"] and s["router"] else 1
elif name == "sleep":
    s["slept"] += float(args[0])
elif args[-1] == "device":
    print("eth0:ethernet\\n" + "wlan0:wifi\\nlo:loopback" * s["wifi"])
elif "GENERAL.CON-UUID" in args:
    print("home" if s["ap"] else "")
elif line.endswith("UUID,TYPE connection show"):
    print("cable:802-3-ethernet\\nhome:802-11-wireless")
elif "show" in args:
    print(s["flags"] if args[3].endswith("psk-flags") else s["live"])
elif "modify" in args:
    s["live"] = args[-1]
    if "--temporary" not in args:
        s["saved"] = args[-1]
elif "up" in args:
    s["ups"] += 1
    refusals = "refuse_locked" if s["live"] else "refuse_free"
    if s[refusals]:
        s[refusals] -= 1
        s["ap"], code = "", 4
    else:
        s["ap"] = s["live"] or s["best"]
else:
    sys.exit("unexpected: " + line)
file.write_text(json.dumps(s))
sys.exit(code)
''' % sys.executable


@pytest.fixture
def pi(tmp_path):
    for name in ("nmcli", "iw", "ip", "ping", "sleep"):
        (tmp_path / name).write_text(TOOL)
        (tmp_path / name).chmod(0o755)
    start = dict(wifi=True, ap=NEAR, best=NEAR, live="", saved="", flags="0", router=True,
                 refuse_locked=0, refuse_free=0, ups=0, slept=0)

    def run(want, **changes):
        file = tmp_path / "state.json"
        now = json.loads(file.read_text()) if file.exists() else start
        file.write_text(json.dumps({**now, "ups": 0, **changes}))
        p = subprocess.run(["bash", str(SCRIPT), want], capture_output=True, text=True, timeout=60,
                           env={**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}"})
        assert not p.stderr
        return p.returncode, p.stdout, json.loads(file.read_text())
    return run


def test_stays_on_the_access_point_it_is_using(pi):
    code, out, s = pi("lock")
    assert (code, s["saved"], s["ap"]) == (0, NEAR, NEAR) and f"Kept on access point {NEAR}." in out
    code, out, s = pi("lock")
    assert (code, s["ups"]) == (0, 0) and "Already kept" in out
    code, out, s = pi("unlock", best=FAR)
    assert (code, s["saved"], s["ap"]) == (0, "", FAR) and FAR in out
    code, out, s = pi("unlock")
    assert (code, s["ups"]) == (0, 0) and "already chooses" in out


def test_one_refusal_is_not_the_end(pi):
    code, _, s = pi("lock", refuse_locked=1)
    assert (code, s["saved"], s["ap"]) == (0, NEAR, NEAR)


@pytest.mark.parametrize("refusals", [0, 4])
def test_goes_back_if_it_cannot_reconnect(pi, refusals):
    """And saves nothing, so that pulling the plug halfway undoes it too."""
    code, out, s = pi("lock", refuse_locked=99, refuse_free=refusals)
    assert (code, s["saved"], s["live"], s["ap"]) == (1, "", "", NEAR)
    assert "back to how it was" in out


@pytest.mark.parametrize("trouble, why", [
    (dict(wifi=False), "no Wi-Fi"), (dict(ap=""), "not on Wi-Fi"),
    (dict(router=False), "router is not answering"), (dict(flags="1"), "password is not saved")])
def test_leaves_the_wifi_alone_when_unsure(pi, trouble, why):
    code, out, s = pi("lock", **trouble)
    assert (code, s["ups"], s["live"], s["saved"]) == (1, 0, "", "") and why in out


def test_unlocks_when_the_access_point_is_gone(pi):
    code, _, s = pi("unlock", ap="", live=FAR, saved=FAR)
    assert (code, s["saved"], s["ap"]) == (0, "", NEAR)
    code, out, s = pi("unlock", ap="", live=FAR, saved=FAR, refuse_free=99)
    assert (code, s["saved"]) == (1, "") and "not connected yet" in out
