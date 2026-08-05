"""How the application's services are built and handed to controllers.

One place assembles everything, so a controller declares what it needs and never reaches
for a global. Nothing here is a module-level singleton (ENGINEERING.md §4): the container
is created per application, which is what lets tests build their own and what keeps the
code free-threading-ready.
"""

import os
import socket
from collections.abc import Sequence
from dataclasses import dataclass
from functools import cached_property

import httpx
import valkey.asyncio as valkey_async
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker
from taskiq import AsyncBroker

from simqx.core.config.keys import build_registry
from simqx.core.config.registry import Registry
from simqx.core.config.store import INVALIDATION_CHANNEL, ConfigStore
from simqx.core.db import create_engine, create_session_factory
from simqx.core.env import Env
from simqx.core.http import create_http_client
from simqx.core.security.netloc import Classifier
from simqx.core.security.tokens import TokenService
from simqx.core.valkey import Publisher, Subscriber, create_client
from simqx.platform.audit.service import AuditService
from simqx.platform.events.delivery import deliver
from simqx.platform.events.publisher import EventBus
from simqx.platform.events.repository import EndpointSnapshot, WebhookRepository
from simqx.platform.events.sinks import AuditSink, LogSink
from simqx.platform.events.webhooks import Delivery, WebhookSink
from simqx.platform.identity.grants import GrantService
from simqx.platform.identity.permissions import PermissionRegistry, build_permission_registry
from simqx.platform.identity.ratelimit import SigninRateLimiter
from simqx.platform.identity.revocation import RevocationStore
from simqx.platform.identity.scim.service import ScimService
from simqx.platform.identity.services.accounts import AccountService, DeletionHooks
from simqx.platform.identity.services.auth import AuthService
from simqx.platform.identity.services.bootstrap import BootstrapService
from simqx.platform.identity.services.groups import GroupService
from simqx.platform.identity.services.oidc import OidcService
from simqx.platform.tasks.broker import build_broker
from simqx.platform.tasks.declare import DeclaredTask, TaskRegistry

#: The session lifetime used before the configuration store can be consulted. The
#: token service needs a value at construction, and configuration is a database read;
#: the settings controller rebuilds the service when an administrator changes it.
DEFAULT_SESSION_LIFETIME = '7d'


@dataclass
class Container:
    """Everything the application needs, built once per process."""

    env: Env
    engine: AsyncEngine

    @cached_property
    def sessions(self) -> async_sessionmaker[AsyncSession]:
        return create_session_factory(self.engine)

    @cached_property
    def valkey(self) -> valkey_async.Valkey | None:
        """The shared store, or `None` on a single-worker deployment."""
        return create_client(self.env)

    @cached_property
    def http(self) -> httpx.AsyncClient:
        """The one outbound client (P0 §4). Every caller takes this, not its own."""
        return create_http_client()

    @cached_property
    def endpoints(self) -> Classifier:
        """Endpoint locality, cached per host — shared so the cache is worth having."""
        return Classifier()

    @cached_property
    def instance(self) -> str:
        """What this process calls itself in an event envelope.

        Host and pid when the deployment has not named it: enough to tell two workers
        apart in a trail, which is the question an envelope's instance answers.
        """
        return self.env.instance_id or f'{socket.gethostname()}:{os.getpid()}'

    @cached_property
    def events(self) -> EventBus:
        """The publish side of the catalog, with every sink this deployment has."""
        return EventBus(
            sinks=[AuditSink(self.audit), LogSink(), self.webhook_sink],
            instance=self.instance,
        )

    @cached_property
    def webhooks(self) -> WebhookRepository:
        return WebhookRepository(self.sessions)

    @cached_property
    def webhook_delivery(self) -> DeclaredTask[Delivery]:
        """The queued POST. Declared once per process, on this container's broker.

        The configuration is read inside the handler, at delivery time: an administrator
        turning webhooks off expects deliveries already queued to stop, not only future ones.
        """

        async def handle(payload: Delivery) -> None:
            await deliver(
                payload,
                client=self.http,
                enabled=await self.config.get('integration.webhooks_enabled'),
                timeout_seconds=await self.config.get('integration.webhook_timeout_seconds'),
            )

        return self.tasks.declare('webhook.deliver', Delivery, handle)

    @cached_property
    def webhook_sink(self) -> WebhookSink:
        return WebhookSink(
            load_endpoints=self._webhook_endpoints,
            accounts_in_groups=self.webhooks.accounts_in_groups,
            queue=self.webhook_delivery.send,
        )

    async def _webhook_endpoints(self) -> Sequence[EndpointSnapshot]:
        """Endpoints to consider for an event, or nothing when the feature is off.

        The switch is checked before the query, so a deployment that has not turned webhooks
        on pays nothing for them on every published event — and off is the default.
        """
        if not await self.config.get('integration.webhooks_enabled'):
            return ()
        return await self.webhooks.enabled_endpoints()

    @cached_property
    def broker(self) -> AsyncBroker:
        """The queue. Stream-backed with a shared store, in-process without one."""
        return build_broker(self.env)

    @cached_property
    def tasks(self) -> TaskRegistry:
        """Every declared task. Domains declare into this as they arrive; empty in P2's
        first tasks, and the outbox relay and scheduled sweeps are its first customers.
        """
        return TaskRegistry(self.broker)

    @cached_property
    def publisher(self) -> Publisher | None:
        return None if self.valkey is None else Publisher(self.valkey)

    @cached_property
    def invalidation(self) -> Subscriber | None:
        return None if self.valkey is None else Subscriber(self.valkey)

    @cached_property
    def config_registry(self) -> Registry:
        return build_registry()

    @cached_property
    def permission_registry(self) -> PermissionRegistry:
        return build_permission_registry()

    @cached_property
    def config(self) -> ConfigStore:
        return ConfigStore(
            self.sessions,
            self.config_registry,
            secret_key=self.env.secret_key,
            publish=self.publisher,
        )

    @cached_property
    def tokens(self) -> TokenService:
        return TokenService(secret_key=self.env.secret_key, lifetime=DEFAULT_SESSION_LIFETIME)

    @cached_property
    def revocations(self) -> RevocationStore:
        return RevocationStore(self.sessions)

    @cached_property
    def limiter(self) -> SigninRateLimiter:
        return SigninRateLimiter()

    @cached_property
    def deletion_hooks(self) -> DeletionHooks:
        """Registered by domains as they arrive; empty in P1.

        Every hook erases what its domain holds for a person, and a failure aborts the
        deletion — see `AccountService.delete`.
        """
        return DeletionHooks()

    @cached_property
    def audit(self) -> AuditService:
        return AuditService(self.sessions)

    @cached_property
    def auth(self) -> AuthService:
        return AuthService(
            self.sessions,
            tokens=self.tokens,
            revocations=self.revocations,
            config=self.config,
            limiter=self.limiter,
        )

    @cached_property
    def accounts(self) -> AccountService:
        return AccountService(
            self.sessions,
            revocations=self.revocations,
            permissions=self.permission_registry,
            hooks=self.deletion_hooks,
        )

    @cached_property
    def groups(self) -> GroupService:
        return GroupService(self.sessions, permissions=self.permission_registry)

    @cached_property
    def grants(self) -> GrantService:
        return GrantService(self.sessions, permissions=self.permission_registry)

    @cached_property
    def oidc(self) -> OidcService:
        return OidcService(self.sessions, config=self.config, tokens=self.tokens, client=self.http)

    @cached_property
    def scim(self) -> ScimService:
        return ScimService(self.sessions, config=self.config, hooks=self.deletion_hooks)

    @cached_property
    def bootstrap(self) -> BootstrapService:
        return BootstrapService(self.sessions, config=self.config, tokens=self.tokens)

    async def start(self) -> None:
        """Bring the deployment to a serving state.

        Migrations run under an advisory lock, so every worker may call this and exactly
        one applies them; seeding is conflict-tolerant for the same reason.
        """
        from simqx.core.migrate import upgrade_to_head

        await upgrade_to_head(self.env.database_url)
        inserted = await self.config.seed()
        if inserted:
            from simqx.core.logging import get_logger

            get_logger(__name__).info('config_seeded', keys=len(inserted))

        await self.start_subscriptions()

    async def start_subscriptions(self) -> None:
        """Listen for peers' configuration writes.

        Separate from `start` because it is the one part of startup that needs no
        database: a worker that has finished migrating still has to be told when
        another worker changes a setting, or it serves its snapshot until its own
        next write.
        """
        if self.invalidation is None:
            return

        await self.invalidation.listen(INVALIDATION_CHANNEL, lambda _: self.config.invalidate())

    async def stop(self) -> None:
        """Release what was built, in dependency order, and only what was built.

        Reading through the properties here would *construct* a client in order to
        close it, so shutdown looks in the instance dictionary instead.
        """
        subscriber: Subscriber | None = self.__dict__.get('invalidation')
        if subscriber is not None:
            await subscriber.stop()

        publisher: Publisher | None = self.__dict__.get('publisher')
        if publisher is not None:
            # Notifications already in flight are worth waiting for: dropping one
            # leaves a peer serving a setting an administrator has just changed.
            await publisher.drain()

        client: valkey_async.Valkey | None = self.__dict__.get('valkey')
        if client is not None:
            await client.aclose()

        http: httpx.AsyncClient | None = self.__dict__.get('http')
        if http is not None:
            await http.aclose()

        await self.engine.dispose()


def build_container(env: Env) -> Container:
    return Container(env=env, engine=create_engine(env.database_url))


__all__ = ['DEFAULT_SESSION_LIFETIME', 'Container', 'build_container']
