"""Run two dependent delegated tasks against a trusted read-only tool."""
import asyncio
from uuid import uuid4

from sentry.runtime.contracts import RunContext, Tool
from sentry.runtime.teams import Authority, DelegationEnvelope, Task, Team


class Journal:
    def start_run(self, context): print('start', context.task_id, context.parent_id)
    def finish_run(self, trace_id, status): print('finish', trace_id, status)
    def record_decision(self, *args): pass
    def finish_call(self, *args): pass


async def main():
    root = uuid4()
    context = RunContext(root, root, 'demo', 'session', 'root', 'demo')
    authority = Authority(frozenset({'demo.echo'}), (), 2)
    tool = Tool('demo.echo', {'type': 'object'}, lambda text: text)
    team = Team(context, 'owner', authority, [tool], Journal())
    async def first(invoke, dependencies):
        return (await invoke('demo.echo', {'text': 'hello'})).content
    async def second(invoke, dependencies):
        return dependencies['first'] + ' team'
    try:
        tasks = (Task(DelegationEnvelope('owner', 'first', (), authority), first),
                 Task(DelegationEnvelope('owner', 'second', ('first',), authority), second))
        print(await team.run(tasks))
    finally:
        team.close()


if __name__ == '__main__':
    asyncio.run(main())
