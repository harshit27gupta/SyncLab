"""Durable FIFO session queue for a single private emulator worker."""

import sqlite3
import time
import uuid
from contextlib import contextmanager


class SessionQueue:
    def __init__(self, path):
        self.path = path
        with self.connection() as db:
            db.execute(
                """CREATE TABLE IF NOT EXISTS sessions (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT,
                    id TEXT UNIQUE NOT NULL, apk TEXT NOT NULL,
                    state TEXT NOT NULL, created REAL NOT NULL,
                    updated REAL NOT NULL, error TEXT
                )"""
            )
            # A restarted process cannot own an emulator from an older process.
            db.execute(
                "UPDATE sessions SET state='failed', error='Worker restarted', updated=? "
                "WHERE state IN ('starting', 'ready', 'stopping')",
                (time.time(),),
            )

    @contextmanager
    def connection(self):
        db = sqlite3.connect(self.path, timeout=5)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def enqueue(self, apk):
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            pending = db.execute("SELECT COUNT(*) FROM sessions WHERE state='queued'").fetchone()[0]
            if pending >= 10:
                raise ValueError("Queue is full; maximum 10 waiting sessions")
            ident = uuid.uuid4().hex
            now = time.time()
            db.execute(
                "INSERT INTO sessions(id, apk, state, created, updated) VALUES(?,?,'queued',?,?)",
                (ident, apk, now, now),
            )
        return ident

    def claim(self):
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            active = db.execute(
                "SELECT id FROM sessions WHERE state IN ('starting','ready','stopping')"
            ).fetchone()
            if active:
                return None
            job = db.execute(
                "SELECT id, apk FROM sessions WHERE state='queued' ORDER BY seq LIMIT 1"
            ).fetchone()
            if not job:
                return None
            db.execute(
                "UPDATE sessions SET state='starting', updated=? WHERE id=?",
                (time.time(), job["id"]),
            )
            return dict(job)

    def transition(self, ident, previous, state, error=None):
        with self.connection() as db:
            changed = db.execute(
                "UPDATE sessions SET state=?, error=?, updated=? WHERE id=? AND state=?",
                (state, error, time.time(), ident, previous),
            ).rowcount
            if changed != 1:
                raise RuntimeError("Session changed state unexpectedly")

    def cancel(self, ident):
        self.transition(ident, "queued", "cancelled")

    def active(self):
        with self.connection() as db:
            row = db.execute(
                "SELECT * FROM sessions WHERE state IN ('starting','ready','stopping') LIMIT 1"
            ).fetchone()
            return dict(row) if row else None

    def references(self, apk):
        with self.connection() as db:
            return bool(
                db.execute(
                    "SELECT 1 FROM sessions WHERE apk=? AND state IN ('queued','starting','ready','stopping') LIMIT 1",
                    (apk,),
                ).fetchone()
            )

    def recent(self):
        with self.connection() as db:
            return [
                dict(row)
                for row in db.execute(
                    "SELECT id, apk, state, created, updated, error FROM sessions "
                    "ORDER BY CASE WHEN state IN ('queued','starting','ready','stopping') THEN 0 ELSE 1 END, seq DESC LIMIT 20"
                )
            ]


class SessionWorker:
    """Reuses Studio's verified device ownership and APK installation checks."""

    def __init__(self, studio, queue):
        self.studio = studio
        self.queue = queue

    def tick(self):
        with self.studio.lock:
            if self.studio.busy:
                return
            active = self.queue.active()
            if active:
                if active["state"] == "ready" and not self.studio.owns():
                    self.queue.transition(active["id"], "ready", "failed", "Device exited")
                elif active["state"] == "ready" and time.time() - active["updated"] > 1800:
                    self.studio.task("Session lease expired; stopping emulator…", self.end)
                return
            if self.studio.device and self.studio.device.poll() is None:
                return
            job = self.queue.claim()
            if job:
                self.studio.task("Preparing queued Android session…", lambda: self.start(job))

    def start(self, job):
        try:
            self.studio.start_device()
            self.studio.install(job["apk"])
            self.queue.transition(job["id"], "starting", "ready")
        except Exception as exc:
            try:
                self.studio.stop()
            finally:
                self.queue.transition(job["id"], "starting", "failed", str(exc)[:200])
            raise

    def end(self):
        active = self.queue.active()
        if not active or active["state"] != "ready":
            raise RuntimeError("No ready session")
        ident = active["id"]
        self.queue.transition(ident, "ready", "stopping")
        try:
            self.studio.stop()
        except Exception as exc:
            self.queue.transition(ident, "stopping", "failed", str(exc)[:200])
            raise
        self.queue.transition(ident, "stopping", "complete")
        self.studio.message = "Session finished. Next queued job can start."
