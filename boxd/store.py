"""Durable state: people, received messages, messages waiting to go out, settings."""
import json
import sqlite3
import threading
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS people (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL,
  slot INTEGER UNIQUE NOT NULL,           -- which button, from 0; negative once removed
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
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""

# Columns added since the first version, so an existing box keeps its messages.
ADDED = [("outbox", "attempts", "INTEGER NOT NULL DEFAULT 0"),
         ("outbox", "retry_at", "REAL NOT NULL DEFAULT 0"),
         ("outbox", "archived_at", "REAL"),
         ("inbox", "chat", "TEXT"),
         ("inbox", "ticked", "INTEGER NOT NULL DEFAULT 0"),   # sender told he heard it
         ("inbox", "archived_at", "REAL")]


class Store:
    def __init__(self, path: Path | str):
        self._lock = threading.RLock()
        self._db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA synchronous=FULL")  # the plug will get pulled
        self._db.execute("PRAGMA foreign_keys=ON")
        self._db.executescript(SCHEMA)
        for table, column, kind in ADDED:
            if column not in {r["name"] for r in self._db.execute(f"PRAGMA table_info({table})")}:
                self._db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")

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

    # settings
    def setting(self, key, default=None):
        row = self._one("SELECT value FROM settings WHERE key=?", key)
        return json.loads(row["value"]) if row else default

    def save_setting(self, key, value):
        self._run("INSERT INTO settings VALUES (?,?) ON CONFLICT(key) DO UPDATE "
                  "SET value=excluded.value", key, json.dumps(value))

    # people
    def add_person(self, name, slot, phone=None, lid=None) -> int:
        """Someone removed earlier gets their history back."""
        with self._lock:
            old = self._one("SELECT id FROM people WHERE slot<0 AND (phone=? OR lid=?)", phone, lid)
            if old:
                self.edit_person(old["id"], name, slot, phone, lid)
                return old["id"]
            return self._run("INSERT INTO people (name, slot, phone, lid) VALUES (?,?,?,?)",
                             name, slot, phone, lid).lastrowid

    def edit_person(self, person_id, name, slot, phone=None, lid=None):
        self._run("UPDATE people SET name=?, slot=?, phone=?, lid=? WHERE id=?",
                  name, slot, phone, lid, person_id)

    def remove_person(self, person_id):
        """Frees the button. Their messages stay for the archive."""
        self._run("UPDATE people SET slot=-id WHERE id=?", person_id)

    def learn_identities(self, person, identities):
        """Fill in the WhatsApp identity we did not know yet."""
        for ident in identities:
            column = "lid" if ident.endswith("@lid") else "phone"
            if person[column] is None:
                self._run(f"UPDATE OR IGNORE people SET {column}=? WHERE id=?", ident, person["id"])

    def people(self):
        return self._all("SELECT * FROM people WHERE slot>=0 ORDER BY slot")

    def person_at(self, slot):
        return self._one("SELECT * FROM people WHERE slot=?", slot)

    def person_for(self, identities):
        """The approved person owning any of these identities, else None."""
        for ident in identities:
            row = self._one("SELECT * FROM people WHERE slot>=0 AND (phone=? OR lid=?)",
                            ident, ident)
            if row:
                return row
        return None

    # received
    def add_incoming(self, wa_id, person_id, path, sent_at, chat=None) -> bool:
        """False when we already have it."""
        cur = self._run("INSERT OR IGNORE INTO inbox (wa_id, person_id, path, sent_at, chat) "
                        "VALUES (?,?,?,?,?)", wa_id, person_id, str(path), sent_at, chat)
        return cur.rowcount == 1

    def unticked(self):
        """Heard, but the sender has not been told yet. Oldest first."""
        return self._all("SELECT * FROM inbox WHERE played_at IS NOT NULL AND ticked=0 "
                         "AND chat IS NOT NULL ORDER BY played_at")

    def set_ticked(self, inbox_id):
        self._run("UPDATE inbox SET ticked=1 WHERE id=?", inbox_id)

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
            "WHERE i.played_at IS NULL AND i.failed=0 AND p.slot>=0 GROUP BY p.slot")}

    def last_inbox_id(self) -> int:
        return self._one("SELECT COALESCE(MAX(id),0) m FROM inbox")["m"]

    # outgoing
    def queue_send(self, person_id, path, now) -> int:
        return self._run("INSERT INTO outbox (person_id, path, created_at) VALUES (?,?,?)",
                         person_id, str(path), now).lastrowid

    def sends_since(self, epoch) -> int:
        return self._one("SELECT COUNT(*) n FROM outbox WHERE created_at>?", epoch)["n"]

    def next_outgoing(self, now):
        """Oldest unfinished message that is due. One that is waiting holds up no others."""
        return self._one("SELECT o.*, p.name, p.phone, p.lid, p.slot FROM outbox o "
                         "JOIN people p ON p.id=o.person_id "
                         "WHERE status IN ('pending','uncertain') AND retry_at<=? "
                         "ORDER BY o.id LIMIT 1", now)

    def set_send_status(self, outbox_id, status, wa_id=None, error=None, retry_at=0):
        self._run("UPDATE outbox SET status=?, wa_id=COALESCE(?,wa_id), error=?, retry_at=? "
                  "WHERE id=?", status, wa_id, error, retry_at, outbox_id)

    def begin_send(self, outbox_id):
        """Any id left from an earlier try no longer applies."""
        self._run("UPDATE outbox SET status='sending', wa_id=NULL WHERE id=?", outbox_id)

    def put_off(self, outbox_id, error, retry_at):
        """It did not go out. Each time counts, and makes the next wait longer."""
        self._run("UPDATE outbox SET status='pending', attempts=attempts+1, error=?, retry_at=? "
                  "WHERE id=?", error, retry_at, outbox_id)

    def retry_failed(self, outbox_id):
        self._run("UPDATE outbox SET status='pending', attempts=0, retry_at=0, error=NULL "
                  "WHERE id=? AND status='failed'", outbox_id)

    def recover_interrupted_sends(self):
        """After a crash we cannot know whether a send in progress went out."""
        self._run("UPDATE outbox SET status='uncertain', retry_at=0 WHERE status='sending'")

    def outbox(self, limit=20):
        return self._all("SELECT o.*, p.name FROM outbox o JOIN people p ON p.id=o.person_id "
                         "ORDER BY o.id DESC LIMIT ?", limit)

    # both ways, for parents
    def log(self, limit=40, person_id=None, before=None):
        """Newest first. `before` is the (at, way, id) of the last row already shown."""
        at, way, row_id = before or (None, None, None)
        return self._all(
            "SELECT * FROM ("
            "SELECT 'to' way, o.id, o.person_id person, p.name, o.path, o.created_at at, o.status, "
            "o.error why, NULL heard_at FROM outbox o JOIN people p ON p.id=o.person_id UNION ALL "
            "SELECT 'from', i.id, i.person_id, p.name, i.path, i.sent_at, CASE WHEN i.failed THEN "
            "'unplayable' WHEN i.played_at IS NULL THEN 'waiting' ELSE 'heard' END, NULL, i.played_at "
            "FROM inbox i JOIN people p ON p.id=i.person_id) "
            "WHERE (?1 IS NULL OR person=?1) AND (?2 IS NULL OR (at, way, id) < (?2, ?3, ?4)) "
            "ORDER BY at DESC, way DESC, id DESC LIMIT ?5", person_id, at, way, row_id, limit)

    def log_file(self, way, row_id):
        row = self._one(f"SELECT path FROM {'outbox' if way == 'to' else 'inbox'} WHERE id=?", row_id)
        return row["path"] if row else None

    def removed_people(self):
        """Those whose messages are still in the log."""
        return self._all("SELECT id, name FROM people WHERE slot<0 AND (id IN (SELECT person_id FROM inbox) "
                         "OR id IN (SELECT person_id FROM outbox)) ORDER BY name")

    # archive
    def unarchived(self, limit=200):
        return self._all(
            "SELECT 'outbox' box, o.id, o.path, o.created_at at, p.name FROM outbox o "
            "JOIN people p ON p.id=o.person_id WHERE o.archived_at IS NULL UNION ALL "
            "SELECT 'inbox', i.id, i.path, i.sent_at, p.name FROM inbox i "
            "JOIN people p ON p.id=i.person_id WHERE i.archived_at IS NULL ORDER BY at LIMIT ?", limit)

    def just_before(self, row):
        """The messages before this one, the same way and within two hours: enough for when the clocks go back."""
        box, at = {"outbox": ("outbox", "created_at"), "inbox": ("inbox", "sent_at")}[row["box"]]
        return self._all(
            f"SELECT '{box}' box, m.id, m.path, m.{at} at, p.name FROM {box} m JOIN people p ON p.id=m.person_id "
            f"WHERE m.id<? AND ABS(m.{at}-?)<=7200 ORDER BY m.id", row["id"], row["at"])

    def unarchived_count(self) -> int:
        return self._one("SELECT (SELECT COUNT(*) FROM outbox WHERE archived_at IS NULL) + "
                         "(SELECT COUNT(*) FROM inbox WHERE archived_at IS NULL) n")["n"]

    def set_archived(self, box, row_id, now):
        assert box in ("outbox", "inbox")
        self._run(f"UPDATE {box} SET archived_at=? WHERE id=?", now, row_id)
