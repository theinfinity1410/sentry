"""Register a trusted in-memory repository factory in application code."""
from sentry.connectors.memory import MemoryRepository
from sentry.connectors.registry import RepositoryRegistry

registry = RepositoryRegistry()
registry.register("memory", lambda settings, allowed_paths: MemoryRepository(
    {"notes/welcome.txt": "Hello from memory"}, allowed_paths, settings.exclude
))
