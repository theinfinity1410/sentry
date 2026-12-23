import asyncio
from uuid import uuid4

import pytest

from sentry.runtime.contracts import RunContext, Tool
from sentry.runtime.teams import Authority, DelegationEnvelope, Task, Team


class Journal:
    def __init__(self):
        self.starts, self.finishes, self.calls = [], [], []
    def start_run(self, context): self.starts.append(context)
    def finish_run(self, *args): self.finishes.append(args)
    def record_decision(self, *args): self.calls.append(args)
    def finish_call(self, *args): pass


def setup(max_calls=2):
    root = uuid4()
    context = RunContext(root, root, 'p', 's', 'root', 'v')
    auth = Authority(frozenset({'repo.app.read'}), (('app', ('safe/*', 'safe/narrow/*')),), max_calls)
    tool = Tool('repo.app.read', {'type': 'object'}, lambda path: path)
    journal = Journal()
    return Team(context, 'owner', auth, [tool], journal), journal


def task(name, fn, deps=(), auth=None):
    return Task(DelegationEnvelope('owner', name, deps, auth or Authority(frozenset({'repo.app.read'}), (), 10)), fn)


@pytest.mark.asyncio
async def test_scope_dependencies_and_lineage():
    team, journal = setup()
    async def first(invoke, inputs):
        assert (await invoke('repo.app.read', {'path': 'secret/x'})).reason == 'scope_denied'
        assert (await invoke('repo.app.read', {'path': 'safe/nested/x'})).reason == 'scope_denied'
        return (await invoke('repo.app.read', {'path': 'safe/x'})).content
    async def second(invoke, inputs): return inputs['first']
    result = await team.run((task('first', first), task('second', second, ('first',))))
    assert result['second'].value == 'safe/x'
    assert all(c.parent_id == team.context.trace_id and c.root_id == team.context.root_id for c in journal.starts)
    assert len(journal.finishes) == 2
    team.close()


@pytest.mark.asyncio
async def test_atomic_root_budget_failure_and_skip():
    team, journal = setup(1)
    async def call(invoke, inputs): return (await invoke('repo.app.read', {'path': 'safe/x'})).reason
    async def fail(invoke, inputs): raise ValueError()
    async def never(invoke, inputs): pytest.fail('dependent task started')
    result = await team.run((task('a', call), task('b', call), task('failure', fail), task('skip', never, ('failure',))), concurrency=3)
    assert {result['a'].value, result['b'].value} == {'completed', 'call_limit'}
    assert result['skip'].status == 'skipped'
    team.close()


@pytest.mark.asyncio
async def test_cancel_closes_dispatched_trace():
    team, journal = setup()
    started = asyncio.Event()
    async def block(invoke, inputs):
        started.set()
        await asyncio.Event().wait()
    running = asyncio.create_task(team.run((task('a', block), task('b', block)), concurrency=1))
    await started.wait()
    running.cancel()
    with pytest.raises(asyncio.CancelledError): await running
    assert len(journal.starts) == len(journal.finishes) == 1
    assert journal.finishes[0][1] == 'cancelled'
    team.close()


def test_cycle_rejected():
    async def noop(invoke, inputs): pass
    team, _ = setup()
    async def run():
        with pytest.raises(ValueError):
            await team.run((task('a', noop, ('b',)), task('b', noop, ('a',))))
    asyncio.run(run())
    team.close()


@pytest.mark.asyncio
async def test_invalid_handoff_skips_dependent_and_fanout_is_bounded():
    team, journal = setup()

    async def wrong_type(invoke, inputs):
        return 123

    try:
        bad = Task(task("bad", wrong_type).envelope, wrong_type, result_type=str)
        results = await team.run((bad, task("next", wrong_type, ("bad",))))
        assert results["bad"].status == "failed"
        assert results["next"].status == "skipped"
        with pytest.raises(ValueError, match="task limit"):
            await team.run(tuple(task(str(i), wrong_type) for i in range(127)))
        assert len(journal.starts) == 1
    finally:
        team.close()

@pytest.mark.asyncio
async def test_nested_ancestors_budget_scopes_and_retry():
    team, journal = setup(3)
    middle_auth = Authority(frozenset({'repo.app.read'}), (('app', ('safe/narrow/*',)),), 1)
    async def leaf(invoke, inputs):
        denied = await invoke('repo.app.read', {'path': 'safe/other'})
        allowed = await invoke('repo.app.read', {'path': 'safe/narrow/a'})
        return denied.reason, allowed.reason
    async def middle(invoke, inputs):
        results = await invoke.delegate((task('leaf1', leaf), task('leaf2', leaf)), concurrency=2)
        return [results['leaf1'].value, results['leaf2'].value]
    result = await team.run((task('middle', middle, auth=middle_auth),))
    values = result['middle'].value
    assert {value[0] for value in values} == {'scope_denied'}
    assert {value[1] for value in values} == {'completed', 'call_limit'}
    parent = next(c for c in journal.starts if c.task_id == 'middle')
    assert all(c.parent_id == parent.trace_id for c in journal.starts if c.task_id.startswith('leaf'))
    # Repeated invocations on this root do not reset root accounting.
    async def call(invoke, inputs): return (await invoke('repo.app.read', {'path': 'safe/x'})).reason
    result = await team.run((task('retry', call), task('retry2', call), task('retry3', call)), concurrency=3)
    assert sorted(x.value for x in result.values()) == ['call_limit', 'completed', 'completed']
    team.close()


@pytest.mark.asyncio
async def test_nested_cycle_depth_and_earliest_deadline():
    from datetime import datetime, timedelta, timezone
    team, journal = setup()
    async def leaf(invoke, inputs): pytest.fail('expired task ran')
    async def middle(invoke, inputs):
        with pytest.raises(ValueError):
            await invoke.delegate((task('middle', leaf),))
        expired = DelegationEnvelope('owner', 'expired', (), team.authority, datetime.now(timezone.utc) - timedelta(seconds=1))
        return await invoke.delegate((Task(expired, leaf),))
    result = await team.run((task('middle', middle),))
    assert result['middle'].value['expired'].status == 'failed'
    assert len(journal.starts) == len(journal.finishes)
    team.close()


def test_envelope_rejects_mutable_authority():
    with pytest.raises(TypeError): Authority({'repo.app.read'}, (), 1)
    with pytest.raises(TypeError): Authority(frozenset(), (('app', ['*']),), 1)
    with pytest.raises(ValueError): Authority(frozenset(), (), 1, max_cost=float('nan'))
    with pytest.raises(ValueError): DelegationEnvelope('owner', 'task', [], Authority(frozenset(), (), 1))


@pytest.mark.asyncio
async def test_runtime_team_entry_point(tmp_path):
    from sentry.connectors.memory import MemoryRepository
    from sentry.connectors.registry import RepositoryRegistry
    from sentry.runtime.application import Runtime
    from sentry.runtime.registry import AgentRegistry
    path = tmp_path / 'config.yaml'
    path.write_text('version: 1\nrepositories:\n  app:\n    kind: memory\nprofiles:\n  developer:\n    allow: [repo.app.read]\n    max_calls: 2\n', encoding='utf-8')
    journal = Journal()
    repositories = RepositoryRegistry()
    repositories.register('memory', lambda settings, paths: MemoryRepository({'a': 'ok'}, paths, settings.exclude))
    runtime = Runtime(path, AgentRegistry(), repositories, journal)
    async def run(invoke, inputs): return (await invoke('repo.app.read', {'path': 'a'})).content['content']
    child = Authority(frozenset({'repo.app.read'}), (), 1)
    result = await runtime.run_team('developer', 'owner', (task('one', run, auth=child),), session_id='s')
    assert result['one'].value == 'ok'
    root, child_run = journal.starts
    assert child_run.parent_id == root.trace_id and child_run.root_id == root.trace_id
    assert len(journal.finishes) == 2

@pytest.mark.asyncio
async def test_cancel_dispatched_call_stays_charged_and_closes():
    started = asyncio.Event()
    async def slow(path):
        started.set()
        await asyncio.Event().wait()
    team, journal = setup(1)
    team.tools = (Tool('repo.app.read', {'type': 'object'}, slow),)
    async def call(invoke, inputs):
        return await invoke('repo.app.read', {'path': 'safe/x'})
    run = asyncio.create_task(team.run((task('first', call), task('waiting', call)), concurrency=1))
    await started.wait()
    run.cancel()
    with pytest.raises(asyncio.CancelledError): await run
    async def retry(invoke, inputs): return (await invoke('repo.app.read', {'path': 'safe/x'})).reason
    result = await team.run((task('retry', retry),))
    assert result['retry'].value == 'call_limit'
    assert len(journal.starts) == len(journal.finishes) == 2
    assert all(c.task_id != 'waiting' for c in journal.starts)
    team.close()


@pytest.mark.asyncio
async def test_fail_fast_preserves_completed_and_skips_pending():
    team, _ = setup()
    async def done(invoke, inputs): return 42
    async def fail(invoke, inputs): raise RuntimeError()
    async def skipped(invoke, inputs): pytest.fail('started')
    result = await team.run((task('done', done), task('fail', fail, ('done',)),
                             task('skipped', skipped, ('fail',))), mode='fail_fast')
    assert result['done'].value == 42
    assert result['fail'].status == 'failed' and result['skipped'].status == 'skipped'
    team.close()

@pytest.mark.asyncio
async def test_nested_ancestor_tool_and_cost_limits():
    team, _ = setup(10)
    team.tools = (Tool('repo.app.read', {'type': 'object'}, lambda path: path, max_cost=0.6),)
    parent = Authority(frozenset({'repo.app.read'}), (), 10, (('repo.app.read', 1),), 1.0)
    async def leaf(invoke, inputs):
        return (await invoke('repo.app.read', {'path': 'safe/x'})).reason
    async def middle(invoke, inputs):
        return await invoke.delegate((task('a', leaf), task('b', leaf)), concurrency=2)
    result = await team.run((task('middle', middle, auth=parent),))
    values = result['middle'].value
    assert {values['a'].value, values['b'].value} == {'completed', 'tool_limit'}
    team.close()
