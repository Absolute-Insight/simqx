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
from litestar.response import Redirect

from simqx.api.deps import (
    CurrentAccount,
    Services,
    active,
    provide_account,
    provide_container,
    token_from,
)
from simqx.core.errors import AuthenticationRequiredError, ConflictError
from simqx.platform.identity.services.auth import SESSION_COOKIE

#: Where the provider sends the caller back. It must match byte-for-byte between the
#: authorization request and the code exchange, or the provider refuses the exchange —
#: which is why it is built in one place rather than spelled out at each call site.
CALLBACK_PATH = '/api/v1/auth/oidc/callback'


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

    # Put the account on the scope so the audit middleware can attribute the event. This
    # endpoint does not authenticate — that is the point of it — so without this a sign-in is
    # recorded with no actor and no subject, which is an audit record that cannot answer the
    # one question it exists for.
    request.scope['simqx_account'] = result.account  # type: ignore[typeddict-unknown-key]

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
async def claim(data: SetupRequest, request: Request, services: Services) -> SessionInfo:
    """Create the sysadmin, once.

    Open only while no account exists at all; afterwards it is a conflict, so the window
    closes the moment the deployment is claimed.
    """
    if await services.bootstrap.is_claimed():
        raise ConflictError('This deployment has already been set up.')

    account = await services.bootstrap.create_sysadmin(email=data.email, password=data.password)
    request.scope['simqx_account'] = account  # type: ignore[typeddict-unknown-key]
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


@get('/oidc/start', summary='Begin single sign-on', exclude_from_auth=True, status_code=303)
async def oidc_start(request: Request, services: Services) -> Redirect:
    """Send the caller to the identity provider.

    The redirect URI is derived from the request rather than configured, so a deployment
    reachable at several names does not need one setting per name — and the provider
    rejects anything not registered with it anyway.
    """
    authorization = await services.oidc.begin(redirect_uri=_callback_uri(request))
    return Redirect(path=authorization.url, status_code=303)


@get('/oidc/callback', summary='Complete single sign-on', exclude_from_auth=True, status_code=303)
async def oidc_callback(request: Request, services: Services) -> Redirect:
    """Exchange the code, then hand the browser a session.

    The cookie is httpOnly here as everywhere. The inherited system left exactly this one
    readable so the frontend could collect the token after the redirect, which turned any
    script injection into a session theft; the browser holds the cookie and never needs to
    see inside it.

    The two parameters are read from the query rather than declared as arguments, because
    `state` is a name the framework reserves for application state. This endpoint is a
    browser redirect target that no generated client ever calls, so nothing is lost by
    reading them here — and the alternative was a parameter whose Python name and wire name
    disagreed for a reason unrelated to either.
    """
    code = request.query_params.get('code', '')
    state = request.query_params.get('state', '')
    if not code or not state:
        raise AuthenticationRequiredError('Single sign-on failed.')

    _, token = await services.oidc.complete(code=code, state=state, redirect_uri=_callback_uri(request))
    lifetime = services.tokens.lifetime
    expires_at = dt.datetime.now(dt.UTC) + lifetime if lifetime else None

    return Redirect(
        path='/',
        status_code=303,
        cookies=[_session_cookie(token, expires_at, secure=not services.env.debug)],
    )


def _callback_uri(request: Request) -> str:
    """The absolute callback URL, derived from the request.

    Derived rather than configured so a deployment reachable under several names does not
    need a setting for each. The provider still refuses any redirect URI not registered
    with it, so this cannot be used to send a code somewhere else.
    """
    base = str(request.base_url).rstrip('/')
    return f'{base}{CALLBACK_PATH}'


auth_router = Router(
    path='/auth',
    route_handlers=[sign_in, sign_out, session_info, setup_state, claim, oidc_start, oidc_callback],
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
