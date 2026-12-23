from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import time

import pytest

from sentry.approvals import ApprovalRequest, ApprovalStore
from sentry.automation.scheduler import JobStore, Scheduler, next_instant

UTC = timezone.utc

def dt(value):
    return datetime.fromisoformat(value).replace(tzinfo=UTC)


def test_dst_folds_and_gap():
    first = next_instant(dt('2024-11-03T00:00:00'), 'America/New_York', '01:30')
    second = next_instant(first, 'America/New_York', '01:30')
    assert (first, second) == (dt('2024-11-03T05:30:00'), dt('2024-11-03T06:30:00'))
    assert next_instant(dt('2024-03-10T00:00:00'), 'America/New_York', '02:30') == dt('2024-03-11T06:30:00')


def test_restart_competition_missed_and_controls(tmp_path):
    path = tmp_path / 'jobs.db'
    store = JobStore(path)
    store.create('a', 'alice', 'assistant', 'UTC', '12:00', after=dt('2024-01-01T00:00:00'))
    store.pause('a', 'alice')
    assert JobStore(path).claim(dt('2024-01-04T12:00:00')) is None
    store.resume('a', 'alice')
    calls = []
    def worker(_):
        return Scheduler(JobStore(path), authorize=lambda j: True, execute=lambda j, r: calls.append(r.scheduled_at)).poll(dt('2024-01-04T12:00:00'))
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(worker, range(4)))
    assert len(calls) == len(set(calls)) == 4
    assert len(store.history('a', 'alice')) == 4
    with pytest.raises(KeyError):
        store.history('a', 'bob')
    store.cancel('a', 'alice')
    with pytest.raises(KeyError):
        store.resume('a', 'alice')


def test_authority_approval_and_uncertain_write(tmp_path):
    store = JobStore(tmp_path / 'jobs.db')
    store.create('w', 'alice', 'p', 'UTC', '12:00', after=dt('2024-01-01T00:00:00'), write=True)
    calls = []
    scheduler = Scheduler(store, authorize=lambda j: True, execute=lambda *args: calls.append(args))
    run = scheduler.poll(dt('2024-01-01T12:00:00'))[0]
    assert run.status == 'pending_approval' and not calls
    request = ApprovalRequest('alice', 'p', 'write', {'job_id': 'w', 'scheduled_at': run.scheduled_at.isoformat()}, 'target', 'rev', 'policy', 'diff', time.time() + 60)
    approvals = ApprovalStore()
    token = approvals.request(request, lambda r: True)
    assert not scheduler.execute_pending('w', 'alice', run.scheduled_at, request=request, token='bad', approvals=approvals)
    assert scheduler.execute_pending('w', 'alice', run.scheduled_at, request=request, token=token, approvals=approvals)
    assert not scheduler.execute_pending('w', 'alice', run.scheduled_at, request=request, token=token, approvals=approvals)
    assert len(calls) == 1
    run2 = scheduler.poll(dt('2024-01-02T12:00:00'))[0]
    denied = Scheduler(store, authorize=lambda j: False, execute=lambda *a: pytest.fail('executed'))
    assert not denied.execute_pending('w', 'alice', run2.scheduled_at, request=request, token=token, approvals=approvals)
    assert store.history('w', 'alice')[-1].status == 'pending_approval'


def test_exception_never_retried(tmp_path):
    store = JobStore(tmp_path / 'jobs.db')
    store.create('a', 'alice', 'p', 'UTC', '12:00', after=dt('2024-01-01T00:00:00'))
    def fail(*args):
        raise RuntimeError('outcome unknown')
    scheduler = Scheduler(store, authorize=lambda j: True, execute=fail)
    assert scheduler.poll(dt('2024-01-01T12:00:00'))[0].status == 'uncertain'
    assert Scheduler(JobStore(tmp_path / 'jobs.db'), authorize=lambda j: True, execute=fail).poll(dt('2024-01-01T12:00:00')) == []


def test_cancellation_during_authorization_prevents_dispatch(tmp_path):
    store = JobStore(tmp_path / 'jobs.db')
    store.create('a', 'alice', 'p', 'UTC', '12:00', after=dt('2024-01-01T00:00:00'))

    def authorize(job):
        store.cancel(job.id, job.owner)
        return True

    worker = Scheduler(store, authorize=authorize, execute=lambda *_: pytest.fail('cancelled'))
    assert worker.poll(dt('2024-01-01T12:00:00'))[0].status == 'denied'


def test_uncertain_approved_write_is_never_replayed(tmp_path):
    path = tmp_path / 'jobs.db'
    store = JobStore(path)
    store.create('w', 'alice', 'p', 'UTC', '12:00', after=dt('2024-01-01T00:00:00'), write=True)
    calls = []

    def write(job, run, request):
        calls.append(request.target)
        raise OSError('lost response')

    worker = Scheduler(store, authorize=lambda _: True, execute=write)
    now = dt('2024-01-01T12:00:00')
    run, = worker.poll(now)
    request = ApprovalRequest('alice', 'p', 'write',
        {'job_id': 'w', 'scheduled_at': run.scheduled_at.isoformat()},
        'target', 'rev', 'policy', 'diff', time.time() + 60)
    approvals = ApprovalStore()
    for _ in range(2):
        worker = Scheduler(JobStore(path), authorize=lambda _: True, execute=write)
        token = approvals.request(request, lambda _: True)
        assert not worker.execute_pending('w', 'alice', now, request=request,
                                          token=token, approvals=approvals)
        assert worker.poll(now) == []
    assert calls == ['target']
    assert store.history('w', 'alice')[0].status == 'uncertain'
