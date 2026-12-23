"""Small ASGI API. Configuration and workflow callables are trusted operator input."""
import asyncio
import hashlib
import hmac
import json
import time
from collections import defaultdict, deque
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Webhook:
    owner: str
    secret: bytes = field(repr=False)
    workflow: str
    enabled: bool = False


class API:
    def __init__(self, queue, tokens, workflows, *, grants, webhooks=None, enabled=False,
                 max_body=65536, rate_limit=60, window=60, freshness=300, clock=time.time):
        if max_body < 1 or rate_limit < 1 or window <= 0 or freshness <= 0:
            raise ValueError('invalid limits')
        self.queue, self.tokens, self.workflows = queue, dict(tokens), dict(workflows)
        self.grants = {owner: frozenset(names) for owner, names in grants.items()}
        self.webhooks = dict(webhooks or {})
        if len({hook.secret for hook in self.webhooks.values()}) != len(self.webhooks):
            raise ValueError('each webhook source needs a distinct secret')
        self.enabled, self.max_body, self.rate_limit = enabled, max_body, rate_limit
        self.window, self.freshness, self.clock = window, freshness, clock
        self.rates = defaultdict(deque)
        self.running = {}
        if any(not token or not owner for token, owner in self.tokens.items()):
            raise ValueError('empty credential or owner')
        if any(not w.secret or not w.owner or w.workflow not in self.workflows or w.workflow not in self.grants.get(w.owner, ()) for w in self.webhooks.values()):
            raise ValueError('invalid webhook configuration')

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http':
            return
        status, result = await self._handle(scope, receive)
        data = json.dumps(result, separators=(',', ':')).encode()
        await send({'type': 'http.response.start', 'status': status,
                    'headers': [(b'content-type', b'application/json'), (b'cache-control', b'no-store')]})
        await send({'type': 'http.response.body', 'body': data})

    async def _handle(self, scope, receive):
        if not self.enabled:
            return 404, {'error': 'not found'}
        headers = {}
        for key, value in scope.get('headers', []):
            key = key.lower()
            if key in headers:
                return 400, {'error': 'invalid headers'}
            headers[key] = value
        path, method = scope.get('path', ''), scope.get('method', '')
        hook_name = path[len('/webhooks/'):] if path.startswith('/webhooks/') else None
        hook = self.webhooks.get(hook_name) if hook_name else None
        if hook_name:
            if not hook or not hook.enabled or method != 'POST':
                return 404, {'error': 'not found'}
            owner = hook.owner
        else:
            auth = headers.get(b'authorization', b'')
            owner = next((v for k, v in self.tokens.items()
                          if hmac.compare_digest(auth, ('Bearer ' + k).encode())), None)
            if owner is None:
                return 401, {'error': 'unauthorized'}
        now = self.clock()
        if not hook and not self._admit(owner, now):
            return 429, {'error': 'rate limited'}
        return await self._dispatch(path, method, headers, receive, owner, hook_name, hook)

    def _admit(self, owner, now):
        rate = self.rates[owner]
        while rate and rate[0] <= now - self.window:
            rate.popleft()
        if len(rate) >= self.rate_limit:
            return False
        rate.append(now)
        return True

    async def _dispatch(self, path, method, headers, receive, owner, hook_name, hook):
        body = bytearray()
        if method == 'POST':
            while True:
                message = await receive()
                if message['type'] != 'http.request':
                    return 400, {'error': 'invalid request'}
                chunk = message.get('body', b'')
                if len(body) + len(chunk) > self.max_body:
                    return 413, {'error': 'body too large'}
                body.extend(chunk)
                if not message.get('more_body', False):
                    break
        if hook:
            try:
                timestamp = headers[b'x-sentry-timestamp'].decode('ascii')
                event = headers[b'x-sentry-event-id'].decode('ascii')
                signature = headers[b'x-sentry-signature'].decode('ascii')
                now = self.clock()
                if not timestamp.isdecimal() or abs(now - int(timestamp)) > self.freshness or not event or len(event) > 200 or '.' in event:
                    raise ValueError
                signed = timestamp.encode() + b'.' + event.encode() + b'.' + body
                expected = hmac.new(hook.secret, signed, hashlib.sha256).hexdigest()
                if not hmac.compare_digest(signature, expected):
                    raise ValueError
            except (KeyError, UnicodeError, ValueError, OverflowError):
                return 401, {'error': 'invalid webhook'}
            if not self._admit(owner, now):
                return 429, {'error': 'rate limited'}
            # The body is authenticated but never interpreted as authority or persisted.
            digest = hashlib.sha256(body).hexdigest()
            try:
                job, created = self.queue.accept(owner, hook.workflow, 'webhook:' + hook_name, event, digest)
            except ValueError:
                return 409, {'error': 'event conflict'}
            return 202, {'id': job, 'created': created}
        if path == '/runs' and method == 'POST':
            try:
                key = headers[b'idempotency-key'].decode('ascii')
                payload = json.loads(body)
                if not key or len(key) > 200 or not isinstance(payload, dict) or set(payload) != {'workflow'}:
                    raise ValueError
                workflow = payload['workflow']
                if not isinstance(workflow, str) or workflow not in self.workflows or workflow not in self.grants.get(owner, ()):
                    raise ValueError
            except (KeyError, UnicodeError, ValueError, TypeError, RecursionError):
                return 400, {'error': 'invalid request'}
            digest = hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
            try:
                job, created = self.queue.accept(owner, workflow, 'api', key, digest)
            except ValueError:
                return 409, {'error': 'idempotency conflict'}
            return 202, {'id': job, 'created': created}
        if path == '/runs' and method == 'GET':
            return 200, {'runs': self.queue.history(owner)}
        parts = path.strip('/').split('/')
        if len(parts) == 2 and parts[0] == 'runs':
            job = self.queue.get(owner, parts[1])
            if not job:
                return 404, {'error': 'not found'}
            if method == 'GET':
                return 200, job
            if method == 'DELETE':
                if self.queue.cancel(owner, parts[1]):
                    task = self.running.get(parts[1])
                    if task is not None:
                        task.cancel()
                    return 200, {'status': 'cancelled'}
                return 409, {'error': 'cannot cancel'}
        return 404, {'error': 'not found'}

    async def run_one(self):
        """Claim once; never retry interrupted or uncertain work automatically."""
        if not self.enabled:
            return False
        job = self.queue.claim()
        if not job:
            return False
        job_id, owner, workflow, source = job
        try:
            if workflow not in self.grants.get(owner, ()):
                raise PermissionError('workflow revoked')
            if source.startswith('webhook:'):
                hook = self.webhooks.get(source[len('webhook:'):])
                if not hook or not hook.enabled or hook.owner != owner or hook.workflow != workflow:
                    raise PermissionError('webhook revoked')
            task = asyncio.create_task(self.workflows[workflow](owner))
            self.running[job_id] = task
            try:
                await task
            finally:
                self.running.pop(job_id, None)
        except asyncio.CancelledError:
            self.queue.finish(job_id, 'interrupted')
            if asyncio.current_task().cancelling():
                raise
        except Exception:
            self.queue.finish(job_id, 'failed')
        else:
            self.queue.finish(job_id, 'completed')
        return True
