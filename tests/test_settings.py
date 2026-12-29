"""The settings page, over real http, and the archive with a stand-in for rclone."""
import http.client
import io
import json
import os
import socket
import struct
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
import soundfile as sf

from boxd.archive import Archive, cloud_name
from boxd.audio import SilentAudio
from boxd.box import Box
from boxd.config import Config
from boxd.settings import COOL_DOWN_S, HOME, NOTES, TRIES, Settings
from boxd.sim import FakeRelatives, make_server
from boxd.transport import Incoming

AT = datetime(2026, 12, 21, 22, 34, 10).timestamp()


@pytest.fixture
def site(tmp_path):
    now = SimpleNamespace(t=time.time())
    box = Box(tmp_path, FakeRelatives(tmp_path / "incoming"), lambda cfg: SilentAudio(time.monotonic),
              log=lambda *_: None)
    settings = Settings(box, Archive(box.store, tmp_path / "batch", None), "127.0.0.1", 0,
                        clock=lambda: now.t)
    threading.Thread(target=settings.server.serve_forever, daemon=True).start()
    s = SimpleNamespace(box=box, settings=settings, now=now, cookie=None,
                        password=settings.first_password())

    def ask(method, path, body=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", settings.server.server_address[1], timeout=10)
        h = {"Content-Type": "application/json", **({"Cookie": s.cookie} if s.cookie else {}),
             **(headers or {})}
        c.request(method, path, None if body is None else json.dumps(body), h)
        r = c.getresponse()
        data = r.read()
        s.headers = r.headers
        c.close()
        return r.status, json.loads(data) if "json" in r.headers["Content-Type"] else data

    def login(password=None):
        code, reply = ask("POST", "/api/login", {"password": password or s.password})
        if code == 200:
            s.cookie = s.headers["Set-Cookie"].split(";")[0]
        return code, reply

    s.ask, s.login = ask, login
    s.do = lambda action, **body: ask("POST", f"/api/{action}", body)
    s.state = lambda: ask("GET", "/api/state")[1]
    s.notes = lambda query="": ask("GET", "/api/notes?" + query)[1]
    yield s
    settings.server.shutdown()
    settings.server.server_close()


# getting in
def test_nothing_without_the_password(site):
    assert site.ask("GET", "/")[0] == 200
    for path in ("/api/state", "/api/notes", "/api/sound/to/1"):
        assert site.ask("GET", path)[0] == 401
    for action in ("config", "person", "remove", "pair", "retry", "password"):
        assert site.do(action, id=1)[0] == 401
    site.cookie = "box=guess"
    assert site.ask("GET", "/api/state")[0] == 401
    site.cookie = None
    assert site.login("wrong")[0] == 400
    assert site.login()[0] == 200 and "HttpOnly; SameSite=Strict" in site.headers["Set-Cookie"]
    assert site.ask("GET", "/api/state")[0] == 200


def test_password_is_shown_once_and_not_stored(site):
    assert site.settings.first_password() is None
    assert site.password not in json.dumps(site.box.store.setting("password"))
    site.login()
    assert "password" not in json.dumps(site.state()) and "hash" not in json.dumps(site.state())


def test_guessing_is_slowed_down(site):
    for _ in range(TRIES):
        site.login("wrong")
    assert "Too many" in site.login()[1]["error"]
    site.now.t += COOL_DOWN_S + 1
    assert site.login()[0] == 200


def test_changing_the_password_signs_everyone_out(site):
    site.login()
    assert site.do("password", old="wrong", new="long enough now")[0] == 400
    for bad in ("", "  ", None, "x" * 201):
        assert site.do("password", old=site.password, new=bad)[0] == 400
    assert site.do("password", old=site.password, new="tuna")[0] == 200     # any length will do
    assert site.ask("GET", "/api/state")[0] == 401
    assert site.login()[0] == 400 and site.login("tuna")[0] == 200


def test_other_websites_cannot_post(site):
    site.login()
    code, _ = site.ask("POST", "/api/config", {"volume": 0.1}, {"Content-Type": "text/plain"})
    assert code == 400 and site.box.cfg.volume == Config().volume


# using it
def test_people(site):
    site.login()
    assert site.do("person", name=" Nani ", phone="+91 98000-00001", slot=2)[0] == 200
    nani, = site.state()["people"]
    assert (nani["name"], nani["phone"], nani["slot"]) == ("Nani", "+919800000001", 2)
    for bad, why in [(dict(name="X", phone="98000 00001", slot=0), "country code"),
                     (dict(name="X", phone="+1 555 010 0001", slot=2), "that button"),
                     (dict(name="X", phone="+919800000001", slot=0), "that number"),
                     (dict(name="", phone="+15550100001", slot=0), "name"),
                     (dict(name="X", phone="", slot=0), "phone number"),
                     (dict(name="X", phone="+15550100001", slot=10), "button"),
                     (dict(name="X", phone="+15550100001"), "missing"),
                     (dict(name="X", lid="1@lid; drop", slot=0), "not valid")]:
        code, reply = site.do("person", **bad)
        assert code == 400 and why in reply["error"], (bad, reply)
    site.do("person", id=nani["id"], name="Nani ji", phone="+919800000001", slot=0)
    assert [(p["name"], p["slot"]) for p in site.state()["people"]] == [("Nani ji", 0)]
    site.do("remove", id=nani["id"])
    assert site.state()["people"] == []
    assert site.do("person", id=nani["id"], name="N", phone="+919800000001", slot=0)[0] == 400


def test_new_number_drops_the_old_hidden_id(site):
    site.login()
    i = site.box.store.add_person("Nani", 0, "+919800000001", "5@lid")
    site.do("person", id=i, name="Nani", phone="+919800000001", slot=1)
    assert site.state()["people"][0]["lid"] == "5@lid"
    site.do("person", id=i, name="Nani", phone="+919800000002", slot=1)
    assert site.state()["people"][0]["lid"] is None


def test_moving_the_volume_slider_can_be_heard(site):
    site.login()
    site.box.cfg.quiet_enabled = False
    runs = threading.Thread(target=site.box.run, daemon=True)
    runs.start()
    try:
        site.do("config", max_record_s=30)
        site.do("config", volume=0.4)
        end = time.monotonic() + 5
        while not site.box.audio.log and time.monotonic() < end:
            time.sleep(0.01)
        assert site.box.audio.log == ["volume"] and site.state()["quiet"] is False
    finally:
        site.box.stop()
        runs.join(timeout=5)


def test_the_page_knows_when_it_is_quiet_hours(site):
    site.login()
    site.now.t = datetime(2026, 12, 21, 23).timestamp()
    site.login()
    assert site.state()["quiet"] is True


def test_settings_apply_at_once_and_last(site):
    site.login()
    assert site.do("config", volume=0.4, quiet_start="20:00")[0] == 200
    assert site.box.audio is not None and site.box.controller.cfg.volume == 0.4
    assert site.do("config", volume=40)[0] == 400
    again = Box(site.box.data, FakeRelatives(site.box.data / "incoming"),
                lambda cfg: SilentAudio(time.monotonic))
    assert again.cfg.as_dict()["quiet_start"] == "20:00" and again.cfg.volume == 0.4


def test_strangers_can_be_added(site):
    site.login()
    who = ("5@lid",)
    site.box.mailman.strangers = [Incoming("5@lid", str(i), who, AT + i, "Asha") for i in range(3)]
    s, = site.state()["strangers"]
    assert s["count"] == 3 and s["name"] == "Asha"
    assert site.do("person", name="Asha", phone="", lid="5@lid", slot=0)[0] == 200


def test_failed_messages_can_be_retried(site):
    site.login()
    i = site.box.store.add_person("Gran", 0, "+1")
    m = site.box.store.queue_send(i, "x.flac", AT)
    site.box.store.set_send_status(m, "failed", error="refused")
    assert site.notes()["notes"][0]["why"] == "refused"
    site.do("retry", id=m)
    assert site.notes()["notes"][0]["status"] == "pending"


# the log
def test_every_voice_note_is_in_the_log(site):
    site.login()
    store, sound = site.box.store, site.box.data / "a.flac"
    sf.write(str(sound), np.zeros(48000 * 2), 48000)
    gran, nani = store.add_person("Gran", 0, "+1"), store.add_person("Nani", 1, "+2")
    for i in range(50):                                   # pairs at the very same time
        store.queue_send(gran, sound, AT + i)
        store.add_incoming(f"w{i}", nani if i % 2 else gran, sound, AT + i)
    store.mark_played(50, AT + 99)
    seen, before = [], ""
    for size in (NOTES, NOTES, 100 - 2 * NOTES):
        page = site.notes(before)
        assert len(page["notes"]) == size and page["more"] is (size == NOTES)
        seen += page["notes"]
        last = seen[-1]
        before = f"before={last['at']},{last['way']},{last['id']}"
        store.add_incoming(f"late{size}{len(seen)}", gran, sound, AT + 200)   # does not shift the pages
    assert len({(m["way"], m["id"]) for m in seen}) == 100
    assert [m["at"] for m in seen] == sorted((m["at"] for m in seen), reverse=True)
    newest = {m["way"]: m for m in seen[:2]}
    assert newest["from"] | {"name": "Nani", "status": "heard", "heard_at": AT + 99, "seconds": 2.0} == newest["from"]
    assert newest["to"] | {"name": "Gran", "status": "pending", "heard_at": None} == newest["to"]

    store.remove_person(nani)                             # stays in the log, and can still be picked
    assert site.state()["removed"] == [{"id": nani, "name": "Nani"}]
    page = site.notes(f"person={nani}")
    assert len(page["notes"]) == 25 and {m["name"] for m in page["notes"]} == {"Nani"}
    for bad in ("person=x", "before=1", "before=a,to,1", "before=1,to,1,2"):
        assert site.ask("GET", "/api/notes?" + bad)[0] == 400


def test_parents_can_listen_without_changing_anything(site):
    site.login()
    store, sound = site.box.store, site.box.data / "a.ogg"
    sf.write(str(sound), 0.1 * np.sin(np.arange(48000 * 3) / 20), 48000, format="OGG", subtype="OPUS")
    gran = store.add_person("Gran", 0, "+1")
    store.add_incoming("w", gran, sound, AT, "chat")
    store.queue_send(gran, "gone.flac", AT)
    code, whole = site.ask("GET", "/api/sound/from/1")
    assert code == 200 and site.headers["Content-Type"] == "audio/mpeg"
    assert sf.info(io.BytesIO(whole)).duration == pytest.approx(3, abs=0.1)
    size = len(whole)
    for asked, start, end in (("0-1", 0, 1), ("100-", 100, size - 1), ("-10", size - 10, size - 1), (f"5-{size * 2}", 5, size - 1)):
        code, part = site.ask("GET", "/api/sound/from/1", headers={"Range": f"bytes={asked}"})
        assert (code, site.headers["Content-Range"]) == (206, f"bytes {start}-{end}/{size}")
        assert part == whole[start:end + 1]
    assert site.ask("GET", "/api/sound/from/1", headers={"Range": f"bytes={size}-"})[0] == 416
    assert site.ask("GET", "/api/sound/from/1", headers={"Range": "bytes=junk"}) == (200, whole)
    assert store.unplayed_counts() == {0: 1} and not store.unticked()
    assert site.notes()["notes"][0]["seconds"] is None    # the lost file is listed, but cannot be played
    for path in ("to/1", "from/2", "from/../1", "other/1"):
        assert site.ask("GET", "/api/sound/" + path)[0] == 404


def test_simulator_only_answers_to_this_computer(site):
    server = make_server(site.box, 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        for host, code in (("localhost", 200), ("127.0.0.1:80", 200), ("evil.example", 403)):
            c = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=10)
            c.request("GET", "/state", headers={"Host": host})
            assert c.getresponse().status == code
            c.close()
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture
def home(site):
    if not socket.has_dualstack_ipv6():
        pytest.skip("no IPv6 here")
    server = Settings(site.box, site.settings.archive, HOME, 0).server
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


def test_home_reaches_the_page_on_both_kinds_of_address(home):
    for address in ("127.0.0.1", "::1"):
        c = http.client.HTTPConnection(address, home.server_address[1], timeout=10)
        c.request("GET", "/")
        assert c.getresponse().status == 200, address
        c.close()


@pytest.mark.parametrize("visitor, box, welcome", [
    ("::ffff:192.168.1.5", "::ffff:192.168.1.74", True),                # IPv4
    ("2001:db8:1:1:aaaa::5", "2001:db8:1:1::74", True),
    ("fe80::5%1", "fe80::74%1", True),
    ("2001:db8:1:2::5", "2001:db8:1:1::74", False),
    ("2607:f8b0::5", "2001:db8:1:1::74", False),
], ids=["IPv4", "same network", "same link", "next network", "far away"])
def test_the_internet_is_turned_away_on_ipv6(home, visitor, box, welcome):
    request = SimpleNamespace(getsockname=lambda: (box, 8780, 0, 0))
    assert home.verify_request(request, (visitor, 50000, 0, 0)) is welcome


def test_hanging_up_early_does_not_stop_the_page(home):
    port = home.server_address[1]
    for address in ("127.0.0.1", "::1"):
        for _ in range(20):
            s = socket.create_connection((address, port), timeout=5)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))     # hang up at once
            s.close()
        c = http.client.HTTPConnection(address, port, timeout=5)
        c.request("GET", "/")
        assert c.getresponse().status == 200, address
        c.close()


def test_without_ipv6_the_page_still_opens(site, monkeypatch):
    monkeypatch.setattr(socket, "has_dualstack_ipv6", lambda: False)
    server = Settings(site.box, site.settings.archive, HOME, 0).server
    assert server.address_family == socket.AF_INET
    server.server_close()


def test_failed_start_does_not_use_up_the_password(tmp_path):
    def start(port, settings_port, data):
        return subprocess.Popen(
            [sys.executable, "-m", "boxd.sim", "--silent", "--data", str(tmp_path / data),
             f"--port={port}", f"--settings-port={settings_port}"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

    with socket.socket() as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen()
        taken = busy.getsockname()[1]
        for ports in ((taken, 0), (0, taken)):
            out, err = start(*ports, "d").communicate(timeout=20)
            assert f"Port {taken} is already in use" in err and "Traceback" not in err
    box = start(0, 0, "d")
    try:
        lines = [box.stdout.readline() for _ in range(4)]
        assert "shown only this once" in lines[2]
        out, err = start(0, 0, "d").communicate(timeout=20)
        assert "already running" in err
    finally:
        box.terminate()
        box.communicate(timeout=20)


# archive
RCLONE = '''#!{python}
import filecmp, shutil, sys
from pathlib import Path
verb, flag, src, dst = sys.argv[1:]
src, dst = Path(src), Path(dst)
mode = (src.parent / "mode").read_text() if (src.parent / "mode").exists() else ""
if verb == "copy":
    assert flag == "--immutable"
    if mode == "down": sys.exit("Failed to copy: no such host")
    for f in filter(Path.is_file, src.rglob("*")):
        to = dst / f.relative_to(src)
        if to.exists() and not filecmp.cmp(f, to, False): sys.exit("immutable file modified")
        to.parent.mkdir(parents=True, exist_ok=True)
        to.write_bytes(b"" if mode == "corrupt" else f.read_bytes())
else:
    assert (verb, flag) == ("check", "--one-way")
    for f in filter(Path.is_file, src.rglob("*")):
        to = dst / f.relative_to(src)
        if not to.exists() or not filecmp.cmp(f, to, False): sys.exit("1 differences found")
'''


@pytest.fixture
def cloud(site, tmp_path):
    rclone = tmp_path / "rclone"
    rclone.write_text(RCLONE.replace("{python}", sys.executable))
    rclone.chmod(0o755)
    store = site.box.store
    gran = store.add_person("Gran / Nani", 0, "+1")
    for n in ("his.flac", "hers.ogg"):
        (tmp_path / n).write_bytes(n.encode())
    store.queue_send(gran, tmp_path / "his.flac", AT)
    store.add_incoming("w", gran, tmp_path / "hers.ogg", AT + 60)
    c = SimpleNamespace(store=store, tmp=tmp_path, dst=tmp_path / "cloud", gran=gran,
                        mode=lambda m: (tmp_path / "mode").write_text(m))
    c.a = Archive(store, tmp_path / "batch", str(c.dst), str(rclone), log=lambda *_: None)
    c.files = lambda: sorted(str(p.relative_to(c.dst)) for p in c.dst.rglob("*.*"))
    return c


def test_archives_each_message_once(cloud):
    assert cloud.a.status()["waiting"] == 2
    cloud.a.upload()
    assert cloud.files() == ["2026-12/12-21 22.34 to Gran Nani.flac",
                             "2026-12/12-21 22.35 from Gran Nani.ogg"]
    assert (cloud.dst / cloud.files()[0]).read_bytes() == b"his.flac"
    assert cloud.a.status()["waiting"] == 0 and cloud.a.upload() is False
    assert (cloud.tmp / "his.flac").exists() and not (cloud.tmp / "batch").exists()


def test_messages_in_the_same_minute_get_a_number(cloud):
    def arrives(wa_id, person, secs):
        (cloud.tmp / wa_id).with_suffix(".ogg").write_bytes(wa_id.encode())
        cloud.store.add_incoming(wa_id, person, (cloud.tmp / wa_id).with_suffix(".ogg"), AT + secs)

    awkward = cloud.store.add_person("Gran Nani 2", 1, "+2")
    cloud.a.upload()                         # the first has gone already
    arrives("second", cloud.gran, 70)
    arrives("other", awkward, 75)            # her name is what the second one is now called
    arrives("next minute", cloud.gran, 120)
    cloud.a.upload()
    minute = "2026-12/12-21 22.35 from Gran Nani"
    named = {f: (cloud.dst / f).read_bytes().decode() for f in cloud.files() if "from" in f}
    assert named == {f"{minute}.ogg": "hers.ogg", f"{minute} 2.ogg": "second", f"{minute} 2 2.ogg": "other",
                     "2026-12/12-21 22.36 from Gran Nani.ogg": "next minute"}

    cloud.store._run("UPDATE inbox SET archived_at=NULL")
    cloud.a.upload()                         # the same names again, or --immutable would refuse
    assert len([f for f in cloud.files() if "from" in f]) == 4


def test_an_hour_that_comes_twice_does_not_repeat_a_name():
    row = lambda n, at: {"box": "inbox", "id": n, "path": "a.ogg", "at": at, "name": "Gran"}
    old = os.environ.get("TZ")
    os.environ["TZ"] = "America/Los_Angeles"
    time.tzset()
    try:
        first = datetime(2026, 11, 1, 1, 15).timestamp()
        assert cloud_name(row(1, first)) == "2026-11/11-01 01.15 from Gran.ogg"
        assert cloud_name(row(2, first + 3600), [row(1, first)]) == "2026-11/11-01 01.15 from Gran 2.ogg"
    finally:
        os.environ.pop("TZ") if old is None else os.environ.update(TZ=old)
        time.tzset()


@pytest.mark.parametrize("mode", ["down", "corrupt"])
def test_stays_waiting_until_the_upload_is_verified(cloud, mode):
    cloud.mode(mode)
    with pytest.raises(RuntimeError, match="rclone"):
        cloud.a.upload()
    assert cloud.a.status()["waiting"] == 2
    if mode == "down":
        cloud.mode("")
        cloud.a.upload()
        assert cloud.a.status()["waiting"] == 0


def test_never_replaces_a_file_already_in_the_cloud(cloud):
    cloud.a.upload()
    kept = cloud.dst / cloud.files()[0]
    kept.write_bytes(b"precious")
    cloud.store._run("UPDATE inbox SET archived_at=NULL")
    cloud.store._run("UPDATE outbox SET archived_at=NULL")
    with pytest.raises(RuntimeError, match="immutable"):
        cloud.a.upload()
    assert kept.read_bytes() == b"precious"


def test_missing_file_or_rclone(cloud):
    (cloud.tmp / "his.flac").unlink()
    cloud.a.rclone = str(cloud.tmp / "nowhere")
    with pytest.raises(RuntimeError, match="not installed"):
        cloud.a.upload()
    assert cloud.a.status()["waiting"] == 1


def test_number_fields_match_the_limits():
    import re
    from boxd.config import LIMITS
    page = (Path(__file__).parent.parent / "boxd" / "settings.html").read_text()
    fields = re.findall(r'type="(?:number|range)" name="(\w+)" min="([\d.]+)" max="([\d.]+)"', page)
    assert len(fields) == 4 and all(LIMITS[n] == (float(a), float(b)) for n, a, b in fields)
