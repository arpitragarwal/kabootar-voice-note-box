"""Copies every voice note to cloud storage with rclone. Only ever adds files.

His messages go up at full quality, relatives' as they arrived, in one folder a
month. Files on the box are never deleted here.
"""
import os
import re
import shutil
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path


def cloud_name(row):
    when = datetime.fromtimestamp(row["at"])
    name = " ".join(re.sub(r"[^\w '-]", " ", row["name"]).split()) or "someone"
    way = "to" if row["box"] == "outbox" else "from"
    return (f"{when:%Y-%m}/{when:%Y-%m-%d %H.%M.%S} {way} {name} ({row['id']})"
            f"{Path(row['path']).suffix}")


class Archive:
    def __init__(self, store, batch: Path, remote, rclone="rclone", every_s=600, log=print,
                 clock=time.time):
        self.store, self.batch, self.remote, self.rclone = store, Path(batch), remote, rclone
        self.every_s, self.log, self.clock = every_s, log, clock
        self.last_ok, self.error = None, ""
        self._stop, self._thread = threading.Event(), None

    def start(self):
        if self.remote:
            self._thread = threading.Thread(target=self._run, daemon=True)
            self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)

    def status(self):
        return {"on": bool(self.remote), "last_ok": self.last_ok, "error": self.error,
                "waiting": self.store.unarchived_count()}

    def _run(self):
        while not self._stop.is_set():
            try:
                while self.upload() and not self._stop.is_set():
                    pass
            except Exception as e:
                self.error = str(e)
                self.log(f"archive: {e}")
            self._stop.wait(self.every_s)

    def upload(self):
        """Sends one batch. True if there may be more."""
        rows = self.store.unarchived()
        shutil.rmtree(self.batch, ignore_errors=True)      # links left by an interrupted run
        ready = []
        for row in rows:
            src, dst = Path(row["path"]), self.batch / cloud_name(row)
            if not src.exists():
                self.log(f"archive: {row['box']} {row['id']} has no file any more, skipping it")
                self.store.set_archived(row["box"], row["id"], -1)
                continue
            dst.parent.mkdir(parents=True, exist_ok=True)
            try:
                os.link(src, dst)
            except OSError:
                shutil.copy2(src, dst)
            ready.append(row)
        if ready:
            # --immutable refuses to change a file that is already up there.
            self._rclone("copy", "--immutable")
            self._rclone("check", "--one-way")
            now = self.clock()
            for row in ready:
                self.store.set_archived(row["box"], row["id"], now)
            shutil.rmtree(self.batch, ignore_errors=True)
        self.last_ok, self.error = self.clock(), ""
        return bool(rows)

    def _rclone(self, verb, flag):
        try:
            done = subprocess.run([self.rclone, verb, flag, str(self.batch), self.remote],
                                  capture_output=True, text=True, stdin=subprocess.DEVNULL,
                                  timeout=3600)
        except FileNotFoundError:
            raise RuntimeError("rclone is not installed") from None
        if done.returncode:
            last = (done.stderr.strip().splitlines() or ["no message"])[-1]
            raise RuntimeError(f"rclone {verb} failed: {last}")
