"""Agent adapters: each speaks one coding agent's protocol and turns it into `agent.*` events.

An adapter is pure. It takes the agent's output lines and the owner's commands, and returns an
`Outgoing`: the lines to write to the agent, the events for core, the ack frames for the front
that sent a command, and the chat item updates and facts for the one viewer
(docs/reference/chat-items.md). Sockets, the clock and the spool belong to its caller.
"""
from dataclasses import dataclass, field
from typing import Protocol


@dataclass
class AgentEvent:
    """One `agent.*` event. `fields` carries only allowlisted values: ids, names, labels,
    hashes and states, never a prompt, a message, tool input or output."""
    type: str
    fields: dict
    agent_session_id: str | None = None


@dataclass
class Outgoing:
    lines: list[str] = field(default_factory=list)
    events: list[AgentEvent] = field(default_factory=list)
    acks: list[dict] = field(default_factory=list)
    # Chat item updates and the session's facts when they changed: for the viewer only, never
    # for the spool, core or a log.
    items: list[dict] = field(default_factory=list)
    facts: dict | None = None
    # A history read's items and facts (`Adapter.history`): what the conversation held, for the
    # viewer's replay, and its position for the viewer's `since`: how many of its turns had
    # ended (Codex), or how many updates the adapter had made in its stream `replay_stream`
    # (ACP). They never mix with the live `items` and `facts`.
    replay: list[dict] | None = None
    replay_facts: dict | None = None
    replay_turns: int | None = None
    replay_stream: str | None = None
    # The index of `events[0]` among the line's events: 1 when a line that can open a turn
    # opens none, so its other events keep the indices they have when it does.
    first_index: int = 0
    # The agent cannot go on (Codex refused to open the session's thread): the caller closes
    # its input, as a stop does, so the process ends.
    close: bool = False


class Adapter(Protocol):
    """What the runtime asks of an agent's adapter (`registry.AgentKind.adapter` makes one per
    session). The values are what the agent last reported, or what the session was started
    with until it did."""

    mode: str | None
    model: str | None
    effort: str | None
    agent_session_id: str | None

    @property
    def initialized(self) -> bool:
        """The agent answered the adapter's first request: its process runs and reads."""
        ...

    @property
    def identified(self) -> bool: ...

    @property
    def in_turn(self) -> bool: ...

    @property
    def commands(self) -> tuple[dict, ...]:
        """The session's slash commands, `{name, description, argument_hint}`."""
        ...

    def held(self) -> list[str]:
        """The ids of the requests the agent waits on."""
        ...

    def begin(self, prompt: str | None = None) -> Outgoing:
        """A process a start or resume just opened: its first lines and the first prompt."""
        ...

    def adopt(self, *, identified: bool = True, prompted: bool = False) -> Outgoing:
        """A process that ran before this adapter was made; the bridge replays what it kept."""
        ...

    def note_answered(self, request_ids: list[str]) -> None: ...

    def settle(self) -> Outgoing:
        """The replay ended: the answers held back for replayed requests."""
        ...

    def exited(self) -> Outgoing:
        """The process ended: the acks still owed go out `stale`."""
        ...

    def prompt(self, text: str, ack: str) -> Outgoing: ...

    def decide(self, request_id: str, decision: str | None, answers: dict[str, str] | None,
               ack: str) -> Outgoing: ...

    def interrupt(self, ack: str) -> Outgoing: ...

    def set_mode(self, mode: str, ack: str) -> Outgoing: ...

    def set_model(self, model: str, ack: str, effort: str | None = None) -> Outgoing:
        """`effort` is one of the model's levels in the catalog, or None: the same model
        keeps its effort, another takes its own default. An agent without `live_effort`
        refuses an effort."""
        ...

    def history(self, ack: str, after: int = 0) -> Outgoing | None:
        """A read of the conversation's items from the agent, those of the turns after the
        first `after`, answered as `Outgoing.replay` with an ack marked `replay`; None for an
        agent whose history is its transcript, or while the conversation is not known."""
        ...

    def shutdown(self) -> Outgoing:
        """The owner stopped the session: the lines to write before the caller closes the
        agent's input (an ACP agent's `session/cancel` and its cancelled requests) and their
        events; nothing is written after them."""
        ...

    def on_line(self, line: str, *, replayed: bool = False) -> Outgoing: ...
