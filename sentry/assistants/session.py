"""Bind a trusted launch identity to a fresh assistant turn."""
from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING
from uuid import uuid4

from sentry.runtime.contracts import Result
from .conversations import ConversationStore, Turn
from .profiles import ProfileRegistry

if TYPE_CHECKING:
    from .memory import MemoryStore


@dataclass(frozen=True)
class AssistantContext:
    instructions: str
    history: tuple[Turn, ...]
    recalled: tuple[str, ...]
    message: str


class AssistantSession:
    """Application supplies identity, policy, agent factories and dispatcher.

    Only a new message invokes an agent. History and recalled text remain
    separate from instructions and are never serialized as tool calls.
    """

    def __init__(self, profiles: ProfileRegistry, agents, *, authorize,
                 conversations: ConversationStore | None = None,
                 memory: MemoryStore | None = None):
        self.profiles = profiles
        self.agents = agents
        self.authorize = authorize
        self.conversations = conversations
        self.memory = memory

    async def send(self, owner_id: str, name: str, session_id: str, message: str,
                   dispatcher, *, recall: str | None = None) -> str:
        profile = self.profiles.get(owner_id, name)
        run = dispatcher.context
        if run.profile != name or run.session_id != session_id:
            raise PermissionError("dispatcher scope mismatch")
        turn = Turn("user", message)
        history = ()
        if self.conversations is not None:
            history = tuple(self.conversations.resume(
                owner_id, profile, session_id, authorize=self.authorize))
        elif self.authorize(profile) is not True:
            raise PermissionError("assistant denied by current policy")

        recalled = []
        if recall and profile.memory_enabled and self.memory is not None:
            remaining = 4000
            for entry in self.memory.search(owner_id, name, recall):
                if len(entry.text) > remaining or len(recalled) == 10:
                    break
                recalled.append(entry.text)
                remaining -= len(entry.text)
        context = AssistantContext(profile.instructions, history, tuple(recalled), message)
        agent = self.agents[profile.agent]()
        active = True

        async def invoke(tool, arguments):
            if (not active or tool not in profile.tools
                    or self.profiles.get(owner_id, name) != profile
                    or self.authorize(profile) is not True):
                return Result(uuid4(), "denied", "assistant_scope_denied")
            return await dispatcher.invoke(tool, arguments)

        if self.conversations is not None:
            self.conversations.append(owner_id, name, session_id, turn)
        try:
            reply = Turn("assistant", await agent(invoke, context))
        finally:
            active = False
        if self.conversations is not None:
            self.conversations.append(owner_id, name, session_id, reply)
        return reply.text
