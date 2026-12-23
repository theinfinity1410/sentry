"""SQLite-backed, at-most-once daily scheduling."""
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
import sqlite3
from zoneinfo import ZoneInfo

UTC = timezone.utc


def stamp(value):
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError('aware datetime required')
    return value.astimezone(UTC).isoformat(timespec='microseconds')


def next_instant(after, zone, schedule):
    after = datetime.fromisoformat(stamp(after))
    tz = ZoneInfo(zone)
    wall = time.fromisoformat(schedule)
    if wall.tzinfo is not None:
        raise ValueError('schedule must be a naive local time')
    day = after.astimezone(tz).date() - timedelta(days=1)
    for offset in range(370):
        naive = datetime.combine(day + timedelta(days=offset), wall)
        candidates = set()
        for fold in (0, 1):
            instant = naive.replace(tzinfo=tz, fold=fold).astimezone(UTC)
            if instant.astimezone(tz).replace(tzinfo=None) == naive:
                candidates.add(instant)
        for instant in sorted(candidates):
            if instant > after:
                return instant
    raise ValueError('no occurrence found')


@dataclass(frozen=True)
class Job:
    id: str
    owner: str
    profile: str
    timezone: str
    schedule: str
    next_run: datetime
    status: str
    write: bool


@dataclass(frozen=True)
class Run:
    job_id: str
    scheduled_at: datetime
    status: str


class JobStore:
    def __init__(self, path):
        self.path = str(path)
        with self.connect() as db:
            db.executescript('''CREATE TABLE IF NOT EXISTS jobs (
                id TEXT PRIMARY KEY, owner TEXT NOT NULL, profile TEXT NOT NULL,
                timezone TEXT NOT NULL, schedule TEXT NOT NULL, next_run TEXT NOT NULL,
                status TEXT NOT NULL, is_write INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS runs (job_id TEXT NOT NULL,
                scheduled_at TEXT NOT NULL, status TEXT NOT NULL,
                PRIMARY KEY(job_id, scheduled_at), FOREIGN KEY(job_id) REFERENCES jobs(id));''')

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        try:
            yield db
        finally:
            db.close()

    @staticmethod
    def _job(row):
        return Job(row['id'], row['owner'], row['profile'], row['timezone'], row['schedule'],
                   datetime.fromisoformat(row['next_run']), row['status'], bool(row['is_write']))

    def create(self, job_id, owner, profile, zone, schedule, *, after, write=False):
        if any(not isinstance(v, str) or not v.strip() for v in (job_id, owner, profile, zone, schedule)):
            raise ValueError('identity and schedule must be nonempty strings')
        if type(write) is not bool:
            raise ValueError('write must be boolean')
        first = next_instant(after, zone, schedule)
        with self.connect() as db:
            db.execute("INSERT INTO jobs VALUES (?, ?, ?, ?, ?, ?, 'active', ?)",
                       (job_id, owner, profile, zone, schedule, stamp(first), int(write)))
        return self.get(job_id, owner)

    def get(self, job_id, owner):
        with self.connect() as db:
            row = db.execute('SELECT * FROM jobs WHERE id=? AND owner=?', (job_id, owner)).fetchone()
        if row is None:
            raise KeyError(job_id)
        return self._job(row)

    def set_status(self, job_id, owner, status):
        if status not in ('active', 'paused', 'cancelled'):
            raise ValueError('invalid job status')
        with self.connect() as db:
            result = db.execute("UPDATE jobs SET status=? WHERE id=? AND owner=? AND status != 'cancelled'", (status, job_id, owner))
            if not result.rowcount:
                raise KeyError(job_id)

    def pause(self, job_id, owner):
        self.set_status(job_id, owner, 'paused')

    def resume(self, job_id, owner):
        self.set_status(job_id, owner, 'active')

    def cancel(self, job_id, owner):
        self.set_status(job_id, owner, 'cancelled')

    def history(self, job_id, owner):
        self.get(job_id, owner)
        with self.connect() as db:
            rows = db.execute('SELECT * FROM runs WHERE job_id=? ORDER BY scheduled_at', (job_id,)).fetchall()
        return [Run(r['job_id'], datetime.fromisoformat(r['scheduled_at']), r['status']) for r in rows]

    def claim(self, now):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute("SELECT * FROM jobs WHERE status='active' AND next_run<=? ORDER BY next_run,id LIMIT 1", (stamp(now),)).fetchone()
            if row is None:
                db.commit()
                return None
            job = self._job(row)
            following = next_instant(job.next_run, job.timezone, job.schedule)
            db.execute("INSERT INTO runs VALUES (?, ?, 'claimed')", (job.id, stamp(job.next_run)))
            db.execute('UPDATE jobs SET next_run=? WHERE id=?', (stamp(following), job.id))
            db.commit()
            return job, Run(job.id, job.next_run, 'claimed')

    def transition(self, run, old, new):
        with self.connect() as db:
            result = db.execute('UPDATE runs SET status=? WHERE job_id=? AND scheduled_at=? AND status=?',
                                (new, run.job_id, stamp(run.scheduled_at), old))
            return result.rowcount == 1

    def begin_execution(self, run, old):
        """Serialize the final status check with pause, cancel and competing claims."""
        with self.connect() as db:
            return db.execute(
                """UPDATE runs SET status='uncertain'
                   WHERE job_id=? AND scheduled_at=? AND status=?
                   AND EXISTS (SELECT 1 FROM jobs WHERE id=? AND status='active')""",
                (run.job_id, stamp(run.scheduled_at), old, run.job_id),
            ).rowcount == 1


class Scheduler:
    def __init__(self, store, *, authorize, execute):
        if not callable(authorize) or not callable(execute):
            raise ValueError('callbacks required')
        self.store, self.authorize, self.execute = store, authorize, execute

    def poll(self, now, *, limit=100):
        if type(limit) is not int or limit < 1:
            raise ValueError('limit must be positive')
        results = []
        for _ in range(limit):
            claimed = self.store.claim(now)
            if claimed is None:
                break
            job, run = claimed
            try:
                allowed = self.authorize(job) is True
            except Exception:
                allowed = False
            if not allowed:
                status = 'denied'
            elif job.write:
                status = 'pending_approval'
            else:
                status = 'uncertain'
            if status == 'uncertain' and not self.store.begin_execution(run, 'claimed'):
                status = 'denied'
            if status != 'uncertain':
                self.store.transition(run, 'claimed', status)
            else:
                try:
                    self.execute(job, run)
                except Exception:
                    pass
                else:
                    self.store.transition(run, 'uncertain', 'succeeded')
                    status = 'succeeded'
            results.append(Run(run.job_id, run.scheduled_at, status))
        return results

    def execute_pending(self, job_id, owner, scheduled_at, *, request, token, approvals):
        """Use a freshly constructed operation request; executor must enforce it at write time."""
        job = self.store.get(job_id, owner)
        run = Run(job_id, datetime.fromisoformat(stamp(scheduled_at)), 'pending_approval')
        if not job.write or job.status != 'active':
            return False
        try:
            request = deepcopy(request)
            if (request.actor != owner or request.profile != job.profile or
                    request.arguments.get('job_id') != job_id or
                    request.arguments.get('scheduled_at') != run.scheduled_at.isoformat() or
                    self.authorize(job) is not True):
                return False
        except Exception:
            return False
        if not self.store.transition(run, 'pending_approval', 'authorizing'):
            return False
        try:
            valid = approvals.consume(token, request) is True
        except Exception:
            valid = False
        if not valid:
            self.store.transition(run, 'authorizing', 'pending_approval')
            return False
        if not self.store.begin_execution(run, 'authorizing'):
            self.store.transition(run, 'authorizing', 'pending_approval')
            return False
        try:
            self.execute(job, run, request)
        except Exception:
            return False
        self.store.transition(run, 'uncertain', 'succeeded')
        return True
