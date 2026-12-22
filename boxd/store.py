"""Durable state: people, received messages, messages waiting to go out."""
import sqlite3
import threading
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS people (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL,
  slot INTEGER UNIQUE NOT NULL,           -- which button, from 0
  phone TEXT UNIQUE, lid TEXT UNIQUE      -- WhatsApp's two identities
);
CREATE TABLE IF NOT EXISTS inbox (
  id INTEGER PRIMARY KEY, wa_id TEXT NOT NULL,
  person_id INTEGER NOT NULL REFERENCES people(id),
  path TEXT NOT NULL, sent_at REAL NOT NULL,
  played_at REAL, failed INTEGER NOT NULL DEFAULT 0,
  UNIQUE (person_id, wa_id)
);
CREATE TABLE IF NOT EXISTS outbox (
  id INTEGER PRIMARY KEY,
  person_id INTEGER NOT NULL REFERENCES people(id),
  path TEXT NOT NULL, created_at REAL NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending', -- pending, sending, uncertain, sent, failed
  wa_id TEXT, error TEXT
);
"""


class Store:
    def __init__(self, path: Path | str):
        self._lock = threading.RLock()
        self._db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA synchronous=FULL")  # the plug will get pulled
        self._db.execute("PRAGMA foreign_keys=ON")
        self._db.executescript(SCHEMA)

    def _all(self, sql, *args):
        with self._lock:
            return self._db.execute(sql, args).fetchall()

    def _one(self, sql, *args):
        with self._lock:
            return self._db.execute(sql, args).fetchone()

    def _run(self, sql, *args):
        with self._lock:
            return self._db.execute(sql, args)

    def close(self):
        with self._lock:
            self._db.close()

    # people
    def add_person(self, name, slot, phone=None, lid=None) -> int:
        return self._run("INSERT INTO people (name, slot, phone, lid) VALUES (?,?,?,?)",
                         name, slot, phone, lid).lastrowid

    def people(self):
        return self._all("SELECT * FROM people ORDER BY slot")

    def person_at(self, slot):
        return self._one("SELECT * FROM people WHERE slot=?", slot)

    def person_for(self, identities):
        """The approved person owning any of these identities, else None."""
        for ident in identities:
            row = self._one("SELECT * FROM people WHERE phone=? OR lid=?", ident, ident)
            if row:
                return row
        return None

    # received
    def add_incoming(self, wa_id, person_id, path, sent_at) -> bool:
        """False when we already have it."""
        cur = self._run("INSERT OR IGNORE INTO inbox (wa_id, person_id, path, sent_at) "
                        "VALUES (?,?,?,?)", wa_id, person_id, str(path), sent_at)
        return cur.rowcount == 1

    def next_unplayed(self, person_id):
        return self._one("SELECT * FROM inbox WHERE person_id=? AND played_at IS NULL "
                         "AND failed=0 ORDER BY sent_at, id LIMIT 1", person_id)

    def last_played(self, person_id):
        return self._one("SELECT * FROM inbox WHERE person_id=? AND played_at IS NOT NULL "
                         "ORDER BY sent_at DESC, id DESC LIMIT 1", person_id)

    def mark_played(self, inbox_id, now):
        self._run("UPDATE inbox SET played_at=? WHERE id=?", now, inbox_id)

    def mark_unplayable(self, inbox_id):
        self._run("UPDATE inbox SET failed=1 WHERE id=?", inbox_id)

    def unplayed_counts(self) -> dict[int, int]:
        """slot -> number waiting"""
        return {r["slot"]: r["n"] for r in self._all(
            "SELECT p.slot, COUNT(*) n FROM inbox i JOIN people p ON p.id=i.person_id "
            "WHERE i.played_at IS NULL AND i.failed=0 GROUP BY p.slot")}

    def last_inbox_id(self) -> int:
        return self._one("SELECT COALESCE(MAX(id),0) m FROM inbox")["m"]

    # outgoing
    def queue_send(self, person_id, path, now) -> int:
        return self._run("INSERT INTO outbox (person_id, path, created_at) VALUES (?,?,?)",
                         person_id, str(path), now).lastrowid

    def sends_since(self, epoch) -> int:
        return self._one("SELECT COUNT(*) n FROM outbox WHERE created_at>?", epoch)["n"]

    def next_outgoing(self):
        """Oldest unfinished message. Uncertain ones are resolved before new sends."""
        return self._one("SELECT o.*, p.name, p.phone, p.lid FROM outbox o "
                         "JOIN people p ON p.id=o.person_id "
                         "WHERE status IN ('pending','uncertain') ORDER BY o.id LIMIT 1")

    def set_send_status(self, outbox_id, status, wa_id=None, error=None):
        self._run("UPDATE outbox SET status=?, wa_id=COALESCE(?,wa_id), error=? WHERE id=?",
                  status, wa_id, error, outbox_id)

    def recover_interrupted_sends(self):
        """After a crash we cannot know whether a send in progress went out."""
        self._run("UPDATE outbox SET status='uncertain' WHERE status='sending'")

    def outbox(self, limit=20):
        return self._all("SELECT o.*, p.name FROM outbox o JOIN people p ON p.id=o.person_id "
                         "ORDER BY o.id DESC LIMIT ?", limit)

    def outgoing_file(self, outbox_id):
        row = self._one("SELECT path FROM outbox WHERE id=?", outbox_id)
        return row["path"] if row else None
