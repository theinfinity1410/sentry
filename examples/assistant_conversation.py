"""Run with python examples/assistant_conversation.py from the repository root."""
from pathlib import Path
from tempfile import TemporaryDirectory

from sentry.assistants.conversations import ConversationStore, Turn
from sentry.assistants.profiles import AssistantProfile

with TemporaryDirectory() as directory:
    path = Path(directory) / "conversations.sqlite"
    ConversationStore(path).append("owner", "helper", "session", Turn("user", "Hello"))
    # The application loads the current trusted profile and policy after restart.
    profile = AssistantProfile("owner", "helper", tools=())
    turns = ConversationStore(path).resume("owner", profile, "session", authorize=lambda current: current.tools == ())
    print(turns)
