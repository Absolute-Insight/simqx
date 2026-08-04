"""Resolving the caller, and the guards that gate a route.

Authentication happens once per request and the result is put on the request scope, so a
route that needs the account, its permissions and its sections does not authenticate three
times.

The token is read from the cookie first and the `Authorization` header second. Browsers
hold an httpOnly cookie they cannot read; programmatic callers send a header. Both are the
same token verified the same way.
"""

from typing import Any

from litestar import Request
from litestar.connection import ASGIConnection
from litestar.di import NamedDependency
from litestar.handlers.base import BaseRouteHandler

from simqx.core.container import Container
from simqx.core.errors import AuthenticationRequiredError
from simqx.platform.identity.models import Account
from simqx.platform.identity.services.auth import (
    SESSION_COOKIE,
    granted_sections,
    require_active,
    require_section,
    require_sysadmin,
)

BEARER_PREFIX = 'Bearer '


def container_of(connection: ASGIConnection) -> Container:
    container = connection.app.state.get('container')
    if container is None:  # pragma: no cover — a misconfigured application
        raise RuntimeError('no container on application state; the app factory builds one')
    return container


def token_from(connection: ASGIConnection) -> str | None:
    cookie = connection.cookies.get(SESSION_COOKIE)
    if cookie:
        return cookie
    header = connection.headers.get('authorization', '')
    if header.startswith(BEARER_PREFIX):
        return header.removeprefix(BEARER_PREFIX).strip()
    return None


async def resolve_account(connection: ASGIConnection) -> Account:
    """The caller, resolved once and cached on the connection scope."""
    cached = connection.scope.get('simqx_account')  # type: ignore[typeddict-item]
    if cached is not None:
        return cached  # type: ignore[return-value]

    token = token_from(connection)
    if not token:
        raise AuthenticationRequiredError()

    account, claims = await container_of(connection).auth.resolve(token)
    connection.scope['simqx_account'] = account  # type: ignore[typeddict-unknown-key]
    connection.scope['simqx_claims'] = claims  # type: ignore[typeddict-unknown-key]
    return account


async def provide_container(request: Request) -> Container:
    return container_of(request)


async def provide_account(request: Request) -> Account:
    return await resolve_account(request)


#: Injected by name from the router's dependency map. `NamedDependency` is the
#: non-deprecated spelling in Litestar 2.24; the older `Dependency(skip_validation=True)`
#: warns and disappears in 3.0.
CurrentAccount = NamedDependency[Account]
Services = NamedDependency[Container]


# -- guards -------------------------------------------------------------------
#
# Guards run before a handler and before its dependencies, so an unauthorised request
# never reaches the code that would have loaded data for it.


async def authenticated(connection: ASGIConnection, _: BaseRouteHandler) -> None:
    await resolve_account(connection)


async def active(connection: ASGIConnection, _: BaseRouteHandler) -> None:
    require_active(await resolve_account(connection))


async def sysadmin_only(connection: ASGIConnection, _: BaseRouteHandler) -> None:
    """The customisation and extensibility surfaces.

    A subadmin holding every section still fails here — P0's governing rule, and the
    reason sections cannot express it.
    """
    require_sysadmin(await resolve_account(connection))


def section(name: str) -> Any:
    """A guard for one administrative section."""

    async def guard(connection: ASGIConnection, _: BaseRouteHandler) -> None:
        account = await resolve_account(connection)
        container = container_of(connection)
        async with container.sessions() as db:
            granted = await granted_sections(db, account)
        require_section(account, name, granted=granted)

    guard.__name__ = f'requires_section_{name}'
    return guard


__all__ = [
    'BEARER_PREFIX',
    'CurrentAccount',
    'Services',
    'active',
    'authenticated',
    'container_of',
    'provide_account',
    'provide_container',
    'resolve_account',
    'section',
    'sysadmin_only',
    'token_from',
]
