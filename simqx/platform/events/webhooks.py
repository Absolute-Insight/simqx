"""Delivering events to administrator-configured endpoints.

Two rules decide whether an endpoint hears about an event.

**Filters** select by name — exact, one prefix wildcard, or everything.

**Targeting** narrows an endpoint to particular people. An endpoint told "these accounts"
hears only about events concerning them, and an event that concerns nobody — the deployment
started, the schema migrated — reaches only *untargeted* endpoints. The other reading, where
an event matching no audience goes to everybody, quietly turns "tell me about these users"
into "tell me about everything", which is the opposite of what the setting says.

What an event concerns is its actor and its subject, and only when that subject is an
account: a group's identifier is not a person's, and treating one as the other would deliver
a group event to an endpoint targeting an account whose identifier happened to collide.

Delivery is queued, never awaited inline. An administrator's endpoint is the one sink that can
be arbitrarily slow or plain gone, and the caller is a request that has already done its work
— so the sink's job is to decide *who* and hand the *how* to a worker with retries.
"""

import uuid
from collections.abc import Awaitable, Callable, Sequence
from typing import Any, Protocol

import msgspec

from simqx.core.logging import get_logger
from simqx.platform.events.envelope import Envelope
from simqx.platform.events.filters import matches

logger = get_logger(__name__)


class Delivery(msgspec.Struct, frozen=True):
    """One event bound for one endpoint. The payload of the delivery task."""

    webhook_id: str
    label: str
    url: str
    event: dict[str, Any]


class Endpoint(Protocol):
    """What delivery needs from a configured endpoint, and no more.

    A protocol rather than the ORM row so the rules are testable without a database: they
    are the part that is easy to get wrong, and a rule that needs a schema to exercise is a
    rule nobody exercises.

    Every member is read-only. Declared as plain attributes they would be mutable, and a
    protocol with a mutable attribute excludes any frozen implementation — which is every
    implementation here, since `EndpointSnapshot` is exactly the detached, frozen row this
    describes. Delivery only ever reads these.
    """

    @property
    def id(self) -> uuid.UUID: ...
    @property
    def label(self) -> str: ...
    @property
    def url(self) -> str: ...
    @property
    def patterns(self) -> tuple[str, ...]: ...
    @property
    def account_ids(self) -> tuple[uuid.UUID, ...]: ...
    @property
    def group_ids(self) -> tuple[uuid.UUID, ...]: ...
    @property
    def is_targeted(self) -> bool: ...


type LoadEndpoints = Callable[[], Awaitable[Sequence[Endpoint]]]
type AccountsInGroups = Callable[[set[uuid.UUID]], Awaitable[set[uuid.UUID]]]
type Queue = Callable[[Delivery], Awaitable[str]]


def concerned_accounts(envelope: Envelope) -> set[uuid.UUID]:
    """The accounts this event is about: whoever did it, and whoever it was done to."""
    found: set[uuid.UUID] = set()

    for candidate in ((envelope.actor or {}).get('id'), _account_subject(envelope)):
        if candidate is None:
            continue
        try:
            found.add(uuid.UUID(str(candidate)))
        except ValueError:
            logger.warning('event_identifier_unreadable', event_name=envelope.name)

    return found


def _account_subject(envelope: Envelope) -> str | None:
    subject = envelope.subject or {}
    return subject.get('id') if subject.get('type') == 'account' else None


class WebhookSink:
    """Decides which endpoints an event goes to, and queues one delivery for each."""

    name = 'webhook'

    def __init__(self, *, load_endpoints: LoadEndpoints, accounts_in_groups: AccountsInGroups, queue: Queue) -> None:
        self._load = load_endpoints
        self._accounts_in_groups = accounts_in_groups
        self._queue = queue

    async def deliver(self, envelope: Envelope) -> None:
        endpoints = [endpoint for endpoint in await self._load() if matches(endpoint.patterns, envelope.name)]
        if not endpoints:
            return

        concerned = concerned_accounts(envelope)
        audience = await self._audience(endpoints, concerned)

        for endpoint in endpoints:
            if endpoint.is_targeted and not self._is_about(endpoint, concerned, audience):
                continue

            payload = Delivery(
                webhook_id=str(endpoint.id),
                label=endpoint.label,
                url=endpoint.url,
                event=msgspec.to_builtins(envelope),
            )
            try:
                await self._queue(payload)
            except Exception:
                # One endpoint failing to queue must not starve the rest, and the publisher's
                # own isolation would have stopped at the first.
                logger.error('webhook_queue_failed', webhook=endpoint.label, event_name=envelope.name)

    async def _audience(self, endpoints: Sequence[Endpoint], concerned: set[uuid.UUID]) -> set[uuid.UUID]:
        """Accounts reachable through the groups these endpoints target.

        Resolved once for all endpoints rather than once each: this runs on every published
        event, and the common case — no endpoint targeting a group — must not pay for the
        feature at all.
        """
        if not concerned:
            return set()

        group_ids = {group_id for endpoint in endpoints for group_id in endpoint.group_ids}
        if not group_ids:
            return set()

        return await self._accounts_in_groups(group_ids)

    def _is_about(self, endpoint: Endpoint, concerned: set[uuid.UUID], audience: set[uuid.UUID]) -> bool:
        if not concerned:
            # An event about nobody reaches untargeted endpoints only, and this endpoint is
            # targeted or the caller would not have asked.
            return False
        if concerned & set(endpoint.account_ids):
            return True
        return bool(endpoint.group_ids and concerned & audience)


__all__ = ['AccountsInGroups', 'Delivery', 'Endpoint', 'LoadEndpoints', 'Queue', 'WebhookSink', 'concerned_accounts']
