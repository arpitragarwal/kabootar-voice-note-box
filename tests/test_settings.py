"""The settings page, over real http, and the archive with a stand-in for rclone."""
import http.client
import json
import socket
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from boxd.archive import Archive
from boxd.audio import SilentAudio
from boxd.box import Box
from boxd.settings import COOL_DOWN_S, TRIES, Settings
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
    yield s
    settings.server.shutdown()
    settings.server.server_close()


# getting in
def test_nothing_without_the_password(site):
    assert site.ask("GET", "/")[0] == 200
    assert site.ask("GET", "/api/state")[0] == 401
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
    assert code == 400 and site.box.cfg.volume == 0.7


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
                     (dict(name="X", phone="+15550100001", slot=8), "button"),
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
    assert site.state()["recent"][0]["why"] == "refused"
    site.do("retry", id=m)
    assert site.state()["recent"][0]["status"] == "pending"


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
    assert cloud.files() == ["2026-12/2026-12-21 22.34.10 to Gran Nani (1).flac",
                             "2026-12/2026-12-21 22.35.10 from Gran Nani (1).ogg"]
    assert (cloud.dst / cloud.files()[0]).read_bytes() == b"his.flac"
    assert cloud.a.status()["waiting"] == 0 and cloud.a.upload() is False
    assert (cloud.tmp / "his.flac").exists() and not (cloud.tmp / "batch").exists()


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
