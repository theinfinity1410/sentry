"""Local, dependency-free E6 configuration example (supply a separate ASGI server)."""
import os
from sentry.api.app import API, Webhook
from sentry.api.queue import Queue


async def summarize(owner):
    # Call a trusted, profile-bound Runtime here; reauthorize before any effects.
    pass


app = API(
    Queue('api-jobs.sqlite3'),
    {os.environ['SENTRY_API_TOKEN']: 'operator'},
    {'summary': summarize},
    grants={'operator': {'summary'}},
    webhooks={'fixture': Webhook('operator', os.environ['SENTRY_WEBHOOK_SECRET'].encode(), 'summary', enabled=True)},
    enabled=True,
)
