"""The WhatsApp link, against a stand-in for wacli and, where present, the real program."""
import json
import os
import shutil
import sqlite3
import stat
import subprocess
import sys
import time
from pathlib import Path

import pytest
import soundfile as sf

from boxd import whatsapp
from boxd.audio import RATE, make_voice_note
from boxd.mailman import Mailman
from boxd.store import Store
from boxd.transport import NotSent, NotYet, Offline, Rejected, Unsure
from boxd.whatsapp import DEFAULT_WACLI, VERSION, WhatsApp, from_jid, to_jid

from test_box import voice

GRAN, GRAN_LID = "15550100001@s.whatsapp.net", "777@lid"
FAKE = Path(__file__).with_name("fake_wacli.py")


def until(check, secs=10):
    end = time.monotonic() + secs
    while not check():
        assert time.monotonic() < end, "timed out"
        time.sleep(0.02)


class Phone:
    """Drives the stand-in, playing WhatsApp and the relatives."""

    def __init__(self, tmp):
        self.now, self.tmp, self.n = time.time(), tmp, 0
        self.log = []
        self.link = self.new_link()
        self.dir = self.link.wa_dir
        (self.dir / "linked").touch()
        self.ogg = tmp / "out.ogg"
        sf.write(str(tmp / "a.flac"), voice(2), RATE)
        make_voice_note(tmp / "a.flac", self.ogg)
        self.control(sound=str(self.ogg))

    def new_link(self):
        return WhatsApp(self.tmp / "data", self.tmp / "wacli", self.log.append, lambda: self.now)

    def control(self, **kw):
        kw.setdefault("sound", str(self.ogg))
        (self.dir / "control.json").write_text(json.dumps({"now": self.now, **kw}))

    def do(self, **what):
        self.n += 1
        tmp = self.dir / f"tmp-{self.n}"
        tmp.write_text(json.dumps(what))
        tmp.rename(self.dir / f"do-{self.n:03d}.json")

    def up(self):
        self.link.start()
        until(lambda: self.link.status()["state"] == "connected")
        return self.link

    def db(self, sql, *args):
        db = sqlite3.connect(self.dir / "wacli.db", isolation_level=None, timeout=10)
        try:
            return db.execute(sql, args).fetchall()
        finally:
            db.close()

    def says(self, chat, wa_id, ts=None, **cols):
        cols = {"chat_jid": chat, "msg_id": wa_id, "sender_jid": chat, "sender_name": "Gran",
                "ts": int(ts or self.now), "from_me": 0, "media_type": "audio", **cols}
        self.db(f"INSERT INTO messages ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                *cols.values())

    def calls(self, *words):
        lines = [json.loads(x) for x in (self.dir / "calls.log").read_text().splitlines()]
        return [c[-1] for c in lines if c[:len(words)] == list(words)]

    def send(self):
        return self.link.send_voice("+15550100001", self.ogg, 2, [50] * 64)


@pytest.fixture
def phone(tmp_path):
    wrapper = tmp_path / "wacli"
    wrapper.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{FAKE}" "$@"\n')
    wrapper.chmod(0o755)
    p = Phone(tmp_path)
    yield p
    p.link.stop()


def test_identities():
    assert to_jid("+15550100001") == GRAN and to_jid(GRAN_LID) == GRAN_LID
    assert from_jid("15550100001:12@s.whatsapp.net") == "+15550100001"
    assert from_jid(GRAN_LID) == GRAN_LID


# connection
def test_follows_the_connection(phone):
    with pytest.raises(Offline):
        phone.send()
    link = phone.up()
    phone.do(event="disconnected")
    until(lambda: link.status()["state"] == "offline")
    with pytest.raises(Offline):
        phone.send()
    phone.do(event="connected")
    until(lambda: link.status()["state"] == "connected")
    phone.do(event="logged_out")
    until(lambda: link.status()["state"] == "unlinked")
    assert "device removed" in link.status()["why"]


def test_linking_by_code(phone):
    (phone.dir / "linked").unlink()
    phone.link.start()
    until(lambda: phone.link.status()["state"] == "unlinked")
    phone.link.pair("+15550109999")
    until(lambda: phone.link.status().get("code") == "ABCD-1234")
    until(lambda: phone.link.status()["state"] == "connected")
    with pytest.raises(ValueError):
        phone.link.pair("+15550109999")


def test_refused_link_says_why(phone):
    (phone.dir / "linked").unlink()
    phone.control(pair="refused")
    phone.link.start()
    until(lambda: phone.link.status()["state"] == "unlinked")
    phone.link.pair("+15550109999")
    until(lambda: phone.link.status().get("why") == "phone rejected the code")


def test_wrong_version_is_not_used(phone, monkeypatch):
    monkeypatch.setattr(whatsapp, "VERSION", "9.9.9")
    phone.link.start()
    until(lambda: phone.link.status()["state"] == "broken")
    assert "0.29.0" in phone.link.status()["why"]


def test_leftover_wacli_is_stopped_after_a_crash(phone):
    link = phone.up()
    pid = link._child.pid
    second = phone.new_link()          # as if the box had died without stopping it
    second._stop_leftover()
    until(lambda: link._child is None or link._child.poll() is not None)
    assert subprocess.run(["ps", "-p", str(pid)], capture_output=True).returncode != 0


def test_leftover_pid_of_another_program_is_left_alone(phone):
    other = subprocess.Popen(["sleep", "30"])
    try:
        phone.link._pidfile.write_text(str(other.pid))
        phone.link._stop_leftover()
        assert other.poll() is None
    finally:
        other.kill()
        other.wait()


def test_private_files(phone):
    phone.up()
    for p in (phone.link.folder, phone.dir, phone.link.folder / "webhook.key"):
        assert stat.S_IMODE(p.stat().st_mode) & 0o077 == 0


# sending
def test_sends_a_voice_note(phone):
    phone.up()
    wa_id = phone.send()
    call, = phone.calls("send", "voice")
    assert call["to"] == GRAN and call["seconds"] == "2" and call["waveform"].count(",") == 63
    assert phone.link.find_sent("+15550100001", phone.ogg, phone.now, None) == wa_id


@pytest.mark.parametrize("how", ["not dispatched", "no upload", "refused 503", "refused 429"])
def test_known_not_sent(phone, how):
    phone.up()
    phone.control(send=how)
    with pytest.raises(NotSent):
        phone.send()


def test_refusal_is_final(phone):
    phone.up()
    phone.control(send="refused 463")
    with pytest.raises(Rejected, match="463"):
        phone.send()


def test_sent_though_wacli_never_answered(phone):
    phone.up()
    phone.control(send="answer lost")
    assert phone.send().startswith("3EB0")


def lose_one(phone):
    phone.up()
    phone.control(send="lost")
    with pytest.raises(Unsure) as e:
        phone.send()
    assert e.value.wa_id.startswith("3EB0")
    return e.value.wa_id


def ask(phone, wa_id):
    return phone.link.find_sent("+15550100001", phone.ogg, phone.now - 5000, wa_id)


def test_lost_confirmation_then_receipt_means_sent(phone):
    wa_id = lose_one(phone)
    with pytest.raises(Unsure):
        ask(phone, wa_id)
    phone.do(receipt=[wa_id])
    until(lambda: phone.link._has_receipt(wa_id))
    assert ask(phone, wa_id) == wa_id


def test_forged_receipt_is_ignored(phone):
    wa_id = lose_one(phone)
    phone.do(receipt=[wa_id], forged=True)
    phone.do(receipt=["another"])
    until(lambda: phone.link._has_receipt("another"))
    assert not phone.link._has_receipt(wa_id)


def test_lost_confirmation_and_no_receipt_means_send_again(phone):
    wa_id = lose_one(phone)
    phone.now += whatsapp.RECEIPT_WAIT_S - 5
    with pytest.raises(Unsure):
        ask(phone, wa_id)
    phone.now += 10
    assert ask(phone, wa_id) is None


def test_no_verdict_while_offline_or_only_just_back(phone):
    wa_id = lose_one(phone)
    phone.do(event="disconnected")
    until(lambda: phone.link.status()["state"] == "offline")
    phone.now += 5000
    with pytest.raises(Unsure):
        ask(phone, wa_id)
    phone.do(event="connected")
    until(lambda: phone.link.status()["state"] == "connected")
    with pytest.raises(Unsure):
        ask(phone, wa_id)
    phone.now += whatsapp.SETTLE_S + 1
    assert ask(phone, wa_id) is None


def test_crash_mid_send_finds_the_right_message(phone):
    wa_id = lose_one(phone)
    with pytest.raises(Unsure) as e:
        ask(phone, None)
    assert e.value.wa_id == wa_id
    phone.db("DELETE FROM local_send_intents")
    assert ask(phone, None) is None        # it never reached the network


# receiving
def test_only_direct_unhandled_voice_notes(phone):
    phone.up()
    phone.says(GRAN, "old", ts=phone.now - 60)
    phone.says(GRAN, "new")
    phone.says(GRAN, "picture", media_type="image")
    phone.says(GRAN, "unsent", deleted_at=5)
    phone.says(GRAN, "mine", from_me=1)
    phone.says("123-456@g.us", "group")
    first, second = phone.link.fetch()
    assert (first.wa_id, second.wa_id, first.sender) == ("old", "new", ("+15550100001",))
    phone.link.ack(first)
    assert [m.wa_id for m in phone.link.fetch()] == ["new"]
    assert [m.wa_id for m in phone.new_link().fetch()] == ["new"]     # remembered on restart


def test_message_that_decrypts_late_still_arrives(phone):
    phone.up()
    phone.says(GRAN, "late", media_type=None)
    phone.says(GRAN, "next")
    phone.link.ack(phone.link.fetch()[0])
    phone.db("UPDATE messages SET media_type='audio' WHERE msg_id='late'")
    assert [m.wa_id for m in phone.link.fetch()] == ["late"]


def test_hidden_id_is_matched_to_the_phone_number(phone):
    phone.up()
    phone.control(lids={GRAN: GRAN_LID})
    phone.says(GRAN_LID, "m")
    assert set(phone.link.fetch()[0].sender) == {"+15550100001", GRAN_LID}


def test_download_retries_then_asks_the_phone(phone):
    phone.up()
    phone.control(media="broken")
    phone.says(GRAN, "../../evil")
    msg, = phone.link.fetch()
    for _ in range(3):
        with pytest.raises(NotYet):
            phone.link.collect(msg)
        with pytest.raises(NotYet):        # too soon: does not even ask
            phone.link.collect(msg)
        phone.now += 3600
    path = phone.link.collect(msg)
    assert path.parent == phone.link.incoming and path.read_bytes() == phone.ogg.read_bytes()
    calls = phone.calls("media", "download")
    assert len(calls) == 4 and [("retry-on-phone" in c) for c in calls] == [False] * 3 + [True]


# together with the mailman
@pytest.fixture
def post(phone):
    phone.store = Store(phone.tmp / "box.db")
    phone.gran = phone.store.add_person("Gran", 0, "+15550100001")
    phone.mail = Mailman(phone.store, phone.link, phone.tmp, log=phone.log.append,
                         clock=lambda: phone.now)
    return phone


def test_round_trip(post):
    post.up()
    post.control(lids={GRAN: GRAN_LID})
    post.says(GRAN_LID, "hello")
    post.says("15550109999@s.whatsapp.net", "spam")
    post.mail.receive()
    post.mail.receive()
    assert post.store.unplayed_counts() == {0: 1}
    assert [m.wa_id for m in post.mail.strangers] == ["spam"]
    assert len(post.calls("media", "download")) == 1          # never fetches a stranger's
    assert post.store.people()[0]["lid"] == GRAN_LID

    row = post.store.next_unplayed(post.gran)
    post.mail.tick_heard()
    assert not post.calls("chats", "mark-read")
    post.store.mark_played(row["id"], post.now)
    post.mail.tick_heard()
    post.mail.tick_heard()
    tick, = post.calls("chats", "mark-read")
    assert (tick["chat"], tick["through-message-id"], tick["receipts"]) == (GRAN_LID, "hello", True)

    post.store.queue_send(post.gran, post.tmp / "a.flac", post.now)
    post.mail.send_all()
    assert post.store.outbox()[0]["status"] == "sent"


def test_stranger_added_later_brings_their_message(post):
    post.up()
    post.says("919800000001@s.whatsapp.net", "namaste")
    post.mail.receive()
    assert post.store.unplayed_counts() == {}
    post.store.add_person("Nani", 1, "+919800000001")
    post.mail.receive()
    assert post.store.unplayed_counts() == {1: 1} and post.mail.strangers == []


def test_uncertain_message_does_not_hold_up_others_or_go_twice(post):
    post.up()
    for _ in range(2):
        post.store.queue_send(post.gran, post.tmp / "a.flac", post.now)
    post.control(send="lost")
    post.mail._send(post.store.next_outgoing(post.now))
    post.control()
    post.mail.send_all()
    assert [r["status"] for r in post.store.outbox()] == ["sent", "uncertain"]
    wa_id = post.store.outbox()[1]["wa_id"]
    post.do(receipt=[wa_id])
    until(lambda: post.link._has_receipt(wa_id))
    post.now += 20
    post.mail.send_all()
    assert [r["status"] for r in post.store.outbox()] == ["sent", "sent"]
    assert len(post.calls("send", "voice")) == 2


def test_failed_send_backs_off_and_recovers(post):
    post.up()
    post.control(send="no upload")
    post.store.queue_send(post.gran, post.tmp / "a.flac", post.now)
    post.mail.send_all()
    post.mail.send_all()
    assert len(post.calls("send", "voice")) == 1
    post.control()
    post.now += 31
    post.mail.send_all()
    assert post.store.outbox()[0]["status"] == "sent"


# the real wacli, on a store that is not linked to any account
@pytest.fixture
def real(tmp_path):
    if not DEFAULT_WACLI.exists():
        pytest.skip(f"wacli {VERSION} is not in .tools")
    link = WhatsApp(tmp_path / "data", log=lambda *_: None)
    link._call("doctor", write=True)       # creates the databases; stays offline
    yield link
    link.stop()


def test_real_wacli_reads(real, tmp_path):
    ogg = tmp_path / "v.ogg"
    sf.write(str(tmp_path / "v.flac"), voice(1), RATE)
    make_voice_note(tmp_path / "v.flac", ogg)
    digest = whatsapp.hashlib.sha256(ogg.read_bytes()).digest()
    db = sqlite3.connect(real.wa_dir / "wacli.db", isolation_level=None)
    now = int(time.time())
    db.execute("INSERT INTO chats (jid, kind) VALUES (?, 'dm')", (GRAN,))
    add = ("INSERT INTO messages (chat_jid,msg_id,sender_jid,ts,from_me,media_type,mime_type,"
           "file_length,file_sha256,local_path) VALUES (?,?,?,?,?,'audio','audio/ogg',?,?,?)")
    db.execute(add, (GRAN, "IN", GRAN, now, 0, ogg.stat().st_size, digest, str(ogg)))
    db.execute("INSERT INTO local_send_intents VALUES (?,?,?)", (GRAN, "OUT", now))
    assert real._intents([GRAN], now) == {"OUT": now}
    db.execute(add, (GRAN, "OUT", "", now, 1, ogg.stat().st_size, digest, None))
    assert real._intents([GRAN]) == {}     # wacli clears it once confirmed
    assert real._confirmed(ogg) == "OUT"
    msg, = real.fetch()
    assert msg.wa_id == "IN" and msg.sender == ("+15550100001",)
    assert real.collect(msg).read_bytes() == ogg.read_bytes()


def test_real_wacli_unlinked(real, tmp_path):
    assert real._right_version() and real._call("auth", "status") == {"authenticated": False}
    real.start()
    until(lambda: real.status()["state"] == "unlinked")
    real._set("connected")                 # pretend, to see how a real failed send looks
    (real.wa_dir / ".send.sock").touch()
    ogg = tmp_path / "v.ogg"
    ogg.write_bytes(b"x")
    with pytest.raises(NotSent, match="not authenticated"):
        real.send_voice("+15550100001", ogg, 1, [1] * 64)


def test_real_wacli_recovers_from_a_pulled_plug(real, tmp_path):
    """A plug pulled while wacli is writing leaves a half-done change, which must be undone first."""
    session = real.wa_dir / "session.db"
    db = sqlite3.connect(session, isolation_level=None)
    db.executescript("PRAGMA cache_size=2; BEGIN IMMEDIATE; CREATE TABLE half_done (x);")
    db.executemany("INSERT INTO half_done VALUES (?)", [("y" * 900,)] * 3000)
    after = tmp_path / "after"
    shutil.copytree(real.wa_dir, after)    # what the SD card holds at that moment
    db.execute("ROLLBACK")
    db.close()
    shutil.rmtree(real.wa_dir)
    after.rename(real.wa_dir)
    assert (real.wa_dir / "session.db-journal").stat().st_size
    with pytest.raises(whatsapp.WacliError, match="readonly database"):
        real._call("auth", "status")       # reading alone can't undo it
    real.start()
    until(lambda: real.status()["state"] == "unlinked")
    assert not (real.wa_dir / "session.db-journal").exists()


def test_real_wacli_accepts_our_sync_flags(real):
    real._listen()
    events = list(real._follow("sync", "--follow", "--events", "--max-reconnect=0",
                               "--stale-threshold=2m", "--webhook=http://127.0.0.1:9/",
                               "--webhook-allow-private", "--webhook-events=receipt",
                               f"--webhook-secret-file={real.folder / 'webhook.key'}"))
    assert events[-1][0] == "error" and "not authenticated" in events[-1][1]["message"]
