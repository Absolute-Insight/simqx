"""Signing in, signing out, and claiming a new deployment.

The session cookie is httpOnly on every path that sets it. The inherited system left the
single-sign-on callback's cookie readable by JavaScript so the frontend could pick the
token up after a redirect, which turned any script injection into full session theft; the
frontend here never needs to read the token, because the cookie travels on its own.
"""

import datetime as dt
import uuid
from typing import Annotated, Any

import msgspec
from litestar import Request, Response, Router, get, post
from litestar.datastructures import Cookie
from litestar.di import Provide

from simqx.api.deps import (
    CurrentAccount,
    Services,
    active,
    provide_account,
    provide_container,
    token_from,
)
from simqx.core.errors import ConflictError
from simqx.platform.identity.services.auth import SESSION_COOKIE


class Credentials(msgspec.Struct, frozen=True):
    email: Annotated[str, msgspec.Meta(min_length=3, max_length=320)]
    password: Annotated[str, msgspec.Meta(min_length=1, max_length=1024)]


class SetupRequest(msgspec.Struct, frozen=True):
    email: Annotated[str, msgspec.Meta(min_length=3, max_length=320)]
    password: Annotated[str, msgspec.Meta(min_length=1, max_length=1024)]


class SessionInfo(msgspec.Struct, frozen=True):
    """Who the caller is, and what they may do.

    The permission document travels with the session so an interface can decide what to
    offer without a second round trip — but every one of those decisions is re-checked on
    the server, because an interface is a convenience and not a control.
    """

    account_id: uuid.UUID
    email: str
    display_name: str
    role: str
    state: str
    permissions: dict[str, Any]
    sections: list[str]
    expires_at: dt.datetime | None


class SetupState(msgspec.Struct, frozen=True):
    claimed: bool


def _session_cookie(token: str, expires_at: dt.datetime | None, *, secure: bool) -> Cookie:
    return Cookie(
        key=SESSION_COOKIE,
        value=token,
        # httpOnly on every path, without exception.
        httponly=True,
        secure=secure,
        samesite='lax',
        path='/',
        max_age=int((expires_at - dt.datetime.now(dt.UTC)).total_seconds()) if expires_at else None,
    )


@post(
    '/sign-in',
    summary='Sign in with a password',
    exclude_from_auth=True,
    status_code=200,
)
async def sign_in(data: Credentials, request: Request, services: Services) -> Response[SessionInfo]:
    """Authenticate and receive a session.

    Every failure — unknown address, wrong password, disabled or pending account — is one
    identical error after the same amount of work.
    """
    result = await services.auth.sign_in(
        email=data.email,
        password=data.password,
        address=request.client.host if request.client else None,
    )

    info = await _session_info(services, result.account, result.expires_at)
    return Response(
        info,
        cookies=[_session_cookie(result.token, result.expires_at, secure=not services.env.debug)],
    )


@post('/sign-out', summary='Sign out', status_code=204, guards=[active])
async def sign_out(request: Request, services: Services) -> Response[None]:
    """Revoke this session durably, and clear the cookie."""
    token = token_from(request)
    if token:
        _, claims = await services.auth.resolve(token)
        await services.auth.sign_out(claims)

    return Response(
        None,
        status_code=204,
        cookies=[Cookie(key=SESSION_COOKIE, value='', path='/', max_age=0, httponly=True)],
    )


@get('/session', summary='The current session', guards=[active])
async def session_info(services: Services, account: CurrentAccount, request: Request) -> SessionInfo:
    claims = request.scope.get('simqx_claims')  # type: ignore[typeddict-item]
    return await _session_info(services, account, getattr(claims, 'expires_at', None))


@get('/setup', summary='Whether this deployment has been claimed', exclude_from_auth=True)
async def setup_state(services: Services) -> SetupState:
    """Lets the interface show a setup screen instead of a sign-in form.

    Says only whether an account exists — never how many, or who.
    """
    return SetupState(claimed=await services.bootstrap.is_claimed())


@post('/setup', summary='Claim this deployment', exclude_from_auth=True, status_code=201)
async def claim(data: SetupRequest, services: Services) -> SessionInfo:
    """Create the sysadmin, once.

    Open only while no account exists at all; afterwards it is a conflict, so the window
    closes the moment the deployment is claimed.
    """
    if await services.bootstrap.is_claimed():
        raise ConflictError('This deployment has already been set up.')

    account = await services.bootstrap.create_sysadmin(email=data.email, password=data.password)
    return await _session_info(services, account, None)


async def _session_info(services: Services, account: Any, expires_at: dt.datetime | None) -> SessionInfo:
    from simqx.platform.identity.services.auth import granted_sections

    permissions = await services.accounts.effective_permissions(account)
    async with services.sessions() as db:
        sections = sorted(await granted_sections(db, account))

    return SessionInfo(
        account_id=account.id,
        email=account.email,
        display_name=account.display_name,
        role=account.role.value,
        state=account.state.value,
        permissions=permissions,
        sections=sections,
        expires_at=expires_at,
    )


auth_router = Router(
    path='/auth',
    route_handlers=[sign_in, sign_out, session_info, setup_state, claim],
    dependencies={'services': Provide(provide_container), 'account': Provide(provide_account)},
    tags=['authentication'],
)

__all__ = [
    'Credentials',
    'SessionInfo',
    'SetupRequest',
    'SetupState',
    'auth_router',
]
