"""Run from the repository root: python examples/scheduled_tasks.py"""
from datetime import datetime, timezone
from tempfile import TemporaryDirectory
from pathlib import Path
from sentry.automation.scheduler import JobStore, Scheduler

with TemporaryDirectory() as directory:
    store = JobStore(Path(directory) / 'jobs.sqlite')
    store.create('daily', 'alice', 'assistant', 'UTC', '09:00',
                 after=datetime(2024, 1, 1, tzinfo=timezone.utc))
    scheduler = Scheduler(store, authorize=lambda job: job.owner == 'alice',
                          execute=lambda job, run: print(job.id, run.scheduled_at))
    scheduler.poll(datetime(2024, 1, 1, 9, tzinfo=timezone.utc))
    print(store.history('daily', 'alice'))
