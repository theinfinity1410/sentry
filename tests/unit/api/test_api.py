import asyncio
import hashlib
import hmac
import json

from sentry.api.app import API, Webhook
from sentry.api.queue import Queue


def request(app, method, path, body=b'', headers=()):
    async def run():
        sent = []
        async def receive():
            return {'type': 'http.request', 'body': body}
        async def send(message):
            sent.append(message)
        await app({'type': 'http', 'method': method, 'path': path, 'headers': list(headers)}, receive, send)
        return sent[0]['status'], json.loads(sent[1]['body'])
    return asyncio.run(run())


def test_api_scope_idempotency_and_execution(tmp_path):
    calls = []
    async def workflow(owner):
        calls.append(owner)
    queue = Queue(tmp_path / 'queue.db')
    app = API(queue, {'a': 'alice', 'b': 'bob'}, {'safe': workflow}, grants={'alice': {'safe'}}, enabled=True)
    headers = [(b'authorization', b'Bearer a'), (b'idempotency-key', b'one')]
    body = b'{"workflow":"safe"}'
    status, first = request(app, 'POST', '/runs', body, headers)
    assert status == 202 and first['created']
    assert request(app, 'POST', '/runs', body, headers)[1] == {'id': first['id'], 'created': False}
    assert request(app, 'POST', '/runs', b'{"workflow":"other"}', headers)[0] == 400
    bob = [(b'authorization', b'Bearer b')]
    assert request(app, 'GET', '/runs/' + first['id'], headers=bob)[0] == 404
    assert request(app, 'DELETE', '/runs/' + first['id'], headers=bob)[0] == 404
    assert asyncio.run(app.run_one()) and calls == ['alice']
    assert request(app, 'GET', '/runs/' + first['id'], headers=headers)[1]['status'] == 'completed'
    assert Queue(tmp_path / 'queue.db').history('bob') == []


def test_webhook_signature_freshness_replay_and_durability(tmp_path):
    async def workflow(owner):
        pass
    queue = Queue(tmp_path / 'queue.db')
    app = API(queue, {}, {'safe': workflow}, grants={'alice': {'safe'}},
              webhooks={'source': Webhook('alice', b'secret', 'safe', True)}, enabled=True, clock=lambda: 1000)
    body = b'{"profile":"attacker"}'
    def headers(timestamp, event, data=body, secret=b'secret'):
        sig = hmac.new(secret, timestamp + b'.' + event + b'.' + data, hashlib.sha256).hexdigest().encode()
        return [(b'x-sentry-timestamp', timestamp), (b'x-sentry-event-id', event), (b'x-sentry-signature', sig)]
    assert request(app, 'POST', '/webhooks/source', body, headers(b'1', b'id'))[0] == 401
    assert request(app, 'POST', '/webhooks/source', body, headers(b'1000', b'id', secret=b'bad'))[0] == 401
    assert request(app, 'POST', '/webhooks/source', body, headers(b'1000', b'id.extra'))[0] == 401
    assert not app.rates['alice']
    status, first = request(app, 'POST', '/webhooks/source', body, headers(b'1000', b'id'))
    assert status == 202 and first['created']
    assert request(app, 'POST', '/webhooks/source', body, headers(b'1000', b'id'))[1]['created'] is False
    assert request(app, 'POST', '/webhooks/source', b'other', headers(b'1000', b'id', b'other'))[0] == 409
    assert Queue(tmp_path / 'queue.db').claim()[0] == first['id']
    assert queue.claim() is None
    queue.interrupt_running()
    assert queue.get('alice', first['id'])['status'] == 'interrupted'


def test_limits_disable_and_cancel(tmp_path):
    async def workflow(owner):
        pass
    q = Queue(tmp_path / 'q')
    app = API(q, {'a': 'alice'}, {'safe': workflow}, grants={'alice': {'safe'}}, enabled=True, max_body=30, rate_limit=3)
    h = [(b'authorization', b'Bearer a'), (b'idempotency-key', b'k')]
    assert request(app, 'POST', '/runs', b'x' * 31, h)[0] == 413
    job = request(app, 'POST', '/runs', b'{"workflow":"safe"}', h)[1]['id']
    assert request(app, 'DELETE', '/runs/' + job, headers=h)[0] == 200
    assert request(app, 'GET', '/runs', headers=h)[0] == 429
    assert q.claim() is None
    app.enabled = False
    assert request(app, 'GET', '/runs', headers=h)[0] == 404


def test_conflict_revocation_and_concurrent_claim(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    async def workflow(owner):
        raise AssertionError('revoked workflow executed')
    q = Queue(tmp_path / 'q')
    app = API(q, {'a': 'alice'}, {'one': workflow, 'two': workflow}, grants={'alice': {'one', 'two'}}, enabled=True)
    h = [(b'authorization', b'Bearer a'), (b'idempotency-key', b'key')]
    job = request(app, 'POST', '/runs', b'{"workflow":"one"}', h)[1]['id']
    assert request(app, 'POST', '/runs', b'{"workflow":"two"}', h)[0] == 409
    app.grants['alice'] = frozenset()
    assert asyncio.run(app.run_one())
    assert q.get('alice', job)['status'] == 'failed'
    q.accept('alice', 'one', 'api', 'next', 'digest')
    with ThreadPoolExecutor(max_workers=2) as pool:
        claims = list(pool.map(lambda _: q.claim(), range(2)))
    assert sum(c is not None for c in claims) == 1


def test_running_cancellation_and_cross_owner(tmp_path):
    async def scenario():
        started = asyncio.Event()
        stopped = asyncio.Event()
        async def workflow(owner):
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                stopped.set()
        q = Queue(tmp_path / 'q')
        app = API(q, {'a': 'alice', 'b': 'bob'}, {'safe': workflow}, grants={'alice': {'safe'}}, enabled=True)
        job, _ = q.accept('alice', 'safe', 'api', 'k', 'd')
        worker = asyncio.create_task(app.run_one())
        await started.wait()
        async def call(owner):
            sent = []
            async def receive():
                return {'type': 'http.request', 'body': b''}
            async def send(message):
                sent.append(message)
            await app({'type': 'http', 'method': 'DELETE', 'path': '/runs/' + job,
                       'headers': [(b'authorization', ('Bearer ' + owner).encode())]}, receive, send)
            return sent[0]['status']
        assert await call('b') == 404
        assert not stopped.is_set()
        assert await call('a') == 200
        await worker
        assert stopped.is_set()
        assert q.get('alice', job)['status'] == 'cancelled'
    asyncio.run(scenario())


def test_disabled_webhook_after_enqueue(tmp_path):
    called = []
    async def workflow(owner):
        called.append(owner)
    q = Queue(tmp_path / 'q')
    app = API(q, {}, {'safe': workflow}, grants={'alice': {'safe'}},
              webhooks={'source': Webhook('alice', b'secret', 'safe', True)}, enabled=True)
    job, _ = q.accept('alice', 'safe', 'webhook:source', 'event', 'digest')
    app.webhooks['source'] = Webhook('alice', b'secret', 'safe', False)
    assert asyncio.run(app.run_one())
    assert not called and q.get('alice', job)['status'] == 'failed'


def test_auth_malformed_and_storage_failure(tmp_path):
    import pytest
    async def workflow(owner):
        pass
    q = Queue(tmp_path / 'q')
    app = API(q, {'a': 'alice'}, {'safe': workflow}, grants={'alice': {'safe'}}, enabled=True, max_body=10000)
    h = [(b'authorization', b'Bearer a'), (b'idempotency-key', b'k')]
    assert request(app, 'GET', '/runs')[0] == 401
    assert request(app, 'POST', '/runs', b'[' * 1500 + b']' * 1500, h)[0] == 400
    assert request(app, 'POST', '/runs', b'{bad', h)[0] == 400
    assert request(app, 'POST', '/runs', b'{}', h + [(b'idempotency-key', b'x')])[0] == 400
    def fail(*args):
        raise OSError('secret storage details')
    q.accept = fail
    with pytest.raises(OSError):
        request(app, 'POST', '/runs', b'{"workflow":"safe"}', h)


def test_cancelled_status_survives_suppressed_cancellation(tmp_path):
    async def scenario():
        started = asyncio.Event()
        async def workflow(owner):
            started.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                pass
        q = Queue(tmp_path / 'q')
        app = API(q, {'a': 'alice'}, {'safe': workflow}, grants={'alice': {'safe'}}, enabled=True)
        job, _ = q.accept('alice', 'safe', 'api', 'k', 'd')
        worker = asyncio.create_task(app.run_one())
        await started.wait()
        assert q.cancel('alice', job)
        app.running[job].cancel()
        await worker
        assert q.get('alice', job)['status'] == 'cancelled'
    asyncio.run(scenario())


def test_webhook_storage_failure_never_acknowledges(tmp_path):
    import pytest
    async def workflow(owner):
        pass
    q = Queue(tmp_path / 'q')
    app = API(q, {}, {'safe': workflow}, grants={'alice': {'safe'}},
              webhooks={'source': Webhook('alice', b'secret', 'safe', True)}, enabled=True, clock=lambda: 1000)
    body = b'event'
    sig = hmac.new(b'secret', b'1000.id.' + body, hashlib.sha256).hexdigest().encode()
    h = [(b'x-sentry-timestamp', b'1000'), (b'x-sentry-event-id', b'id'), (b'x-sentry-signature', sig)]
    def fail(*args):
        raise OSError('storage unavailable')
    q.accept = fail
    with pytest.raises(OSError):
        request(app, 'POST', '/webhooks/source', body, h)
