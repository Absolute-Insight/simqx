"""Publishing an event to every sink, and letting none of them break the caller.

An event is a side effect of something that already happened. The account exists, the
setting is written, the transaction committed — so a sink that cannot deliver must not
undo any of that. A webhook endpoint that is down and an audit table briefly unreachable
are both gaps to log rather than failures to propagate, and P1's audit writer already made
that argument for itself: a visible gap in the trail beats an outage caused by the trail.

Sinks are awaited rather than scheduled. Each one is either a database insert or a queued
task, so the cost is small and bounded, and awaiting means an event is delivered before the
request that caused it is answered — a webhook consumer that then reads back the API sees
the change it was told about. A sink that becomes slow belongs behind the queue, which is
what the webhook sink does.

The exception is the outbox, from Task 2.4: a *projectable* event is written in the
publishing transaction, because a projection that misses an event is silently wrong until
somebody notices and rebuilds it. That is the difference between at-least-once and
best-effort, and the catalog decides it per event rather than per call site.
"""

from collections.abc import Sequence
from typing import Any, Protocol, runtime_checkable

from simqx.core.logging import get_logger
from simqx.platform.events import catalog
from simqx.platform.events import envelope as envelopes
from simqx.platform.events.envelope import Actor, Envelope, Subject

logger = get_logger(__name__)


@runtime_checkable
class Sink(Protocol):
    """Somewhere an event goes. Named, so a failure can say which one failed."""

    name: str

    async def deliver(self, envelope: Envelope) -> None: ...


class EventBus:
    """The publish side of the event catalog."""

    def __init__(self, *, sinks: Sequence[Sink], instance: str) -> None:
        self._sinks: list[Sink] = list(sinks)
        self._instance = instance

    @property
    def sinks(self) -> tuple[Sink, ...]:
        return tuple(self._sinks)

    def add_sink(self, sink: Sink) -> None:
        """Register a sink. Domains and P2's own webhook sink arrive after the container."""
        self._sinks.append(sink)

    async def publish(
        self,
        name: str,
        *,
        source: catalog.Source = catalog.Source.API,
        actor: Actor | None = None,
        subject: Subject | None = None,
        data: dict[str, Any] | None = None,
        allow_undeclared: bool = False,
    ) -> Envelope:
        """Publish a declared event. Returns the envelope, for callers that need it.

        The name is validated before any sink is touched, so an event invented at a call
        site fails at the call site — where the stack trace names the caller — rather than
        half-delivered.
        """
        envelope = envelopes.build(
            name,
            instance=self._instance,
            source=source,
            actor=actor,
            subject=subject,
            data=data,
            allow_undeclared=allow_undeclared,
        )

        for sink in self._sinks:
            try:
                await sink.deliver(envelope)
            except Exception:
                # Deliberately per sink: one endpoint refusing a connection must not stop
                # the audit row that follows it in this list.
                logger.error('event_sink_failed', sink=sink.name, event_name=envelope.name)

        return envelope


__all__ = ['EventBus', 'Sink']
