"""Durable, at-most-once job admission and claim storage."""
import json
import sqlite3
import time
import uuid


class Queue:
    def __init__(self, path):
        self.path = str(path)
        with self._connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS jobs (
                id TEXT PRIMARY KEY, owner TEXT NOT NULL, workflow TEXT NOT NULL,
                source TEXT NOT NULL, dedupe TEXT NOT NULL, digest TEXT NOT NULL,
                status TEXT NOT NULL, created REAL NOT NULL,
                UNIQUE(owner, source, dedupe))""")

    def _connect(self):
        db = sqlite3.connect(self.path, timeout=30)
        db.execute('PRAGMA busy_timeout=30000')
        return db

    def accept(self, owner, workflow, source, key, digest):
        with self._connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT id, digest FROM jobs WHERE owner=? AND source=? AND dedupe=?',
                             (owner, source, key)).fetchone()
            if row:
                if row[1] != digest:
                    raise ValueError('idempotency conflict')
                return row[0], False
            job = uuid.uuid4().hex
            db.execute('INSERT INTO jobs VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
                       (job, owner, workflow, source, key, digest, 'queued', time.time()))
            return job, True

    def get(self, owner, job):
        with self._connect() as db:
            row = db.execute('SELECT id, status, created FROM jobs WHERE owner=? AND id=?',
                             (owner, job)).fetchone()
        return dict(zip(('id', 'status', 'created'), row)) if row else None

    def history(self, owner, limit=100):
        with self._connect() as db:
            rows = db.execute('SELECT id, status, created FROM jobs WHERE owner=? ORDER BY created DESC, id DESC LIMIT ?',
                              (owner, limit)).fetchall()
        return [dict(zip(('id', 'status', 'created'), row)) for row in rows]

    def cancel(self, owner, job):
        with self._connect() as db:
            return bool(db.execute("UPDATE jobs SET status='cancelled' WHERE owner=? AND id=? AND status IN ('queued', 'running')",
                                   (owner, job)).rowcount)

    def claim(self):
        with self._connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute("SELECT id, owner, workflow, source FROM jobs WHERE status='queued' ORDER BY created, id LIMIT 1").fetchone()
            if row:
                db.execute("UPDATE jobs SET status='running' WHERE id=?", (row[0],))
            return row

    def finish(self, job, status):
        if status not in ('completed', 'failed', 'interrupted'):
            raise ValueError('invalid status')
        with self._connect() as db:
            db.execute("UPDATE jobs SET status=? WHERE id=? AND status='running'", (status, job))

    def interrupt_running(self):
        """Call only at startup, after ensuring all previous workers have stopped."""
        with self._connect() as db:
            db.execute("UPDATE jobs SET status='interrupted' WHERE status='running'")
