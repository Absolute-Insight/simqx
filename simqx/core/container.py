"""How the application's services are built and handed to controllers.

One place assembles everything, so a controller declares what it needs and never reaches
for a global. Nothing here is a module-level singleton (ENGINEERING.md §4): the container
is created per application, which is what lets tests build their own and what keeps the
code free-threading-ready.
"""

from dataclasses import dataclass
from functools import cached_property

from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from simqx.core.config.keys import build_registry
from simqx.core.config.registry import Registry
from simqx.core.config.store import ConfigStore
from simqx.core.db import create_engine, create_session_factory
from simqx.core.env import Env
from simqx.core.security.tokens import TokenService
from simqx.platform.audit.service import AuditService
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
    def config_registry(self) -> Registry:
        return build_registry()

    @cached_property
    def permission_registry(self) -> PermissionRegistry:
        return build_permission_registry()

    @cached_property
    def config(self) -> ConfigStore:
        return ConfigStore(self.sessions, self.config_registry, secret_key=self.env.secret_key)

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
        return OidcService(self.sessions, config=self.config, tokens=self.tokens)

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

    async def stop(self) -> None:
        await self.engine.dispose()


def build_container(env: Env) -> Container:
    return Container(env=env, engine=create_engine(env.database_url))


__all__ = ['DEFAULT_SESSION_LIFETIME', 'Container', 'build_container']
