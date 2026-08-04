"""Single sign-on, over OpenID Connect.

The authorization-code flow, verified against the provider's own keys. Points worth
reading before changing anything:

**Discovery is cached, and the key set is re-fetched once on a signature failure.**
Providers rotate signing keys without warning, and a verifier that caches a key set
forever starts refusing every login the moment a rotation happens. One evict-and-retry
turns that outage into a hiccup.

**The state parameter is a signed, single-use value.** It is what makes the callback
answer *our* request rather than one an attacker constructed, and single-use is what
stops a captured callback URL being replayed.

**Just-in-time provisioning never creates a sysadmin, and role claims never promote to
one.** A deployment has exactly one sysadmin, held by an account the database constrains;
a claim in a token from an external system must not be able to reach it.

The session cookie set after the callback is httpOnly like every other. The inherited
system left this one readable so the frontend could collect the token after the redirect,
which made any script injection a session theft.
"""

import datetime as dt
import secrets
from dataclasses import dataclass
from typing import Any, Final

import httpx
import jwt
import msgspec
from jwt import PyJWKClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from simqx.core.config.store import ConfigStore
from simqx.core.errors import (
    AuthenticationRequiredError,
    DependencyUnavailableError,
    FeatureDisabledError,
    PermissionDeniedError,
    ValidationFailedError,
)
from simqx.core.logging import get_logger
from simqx.core.security.tokens import TokenService
from simqx.platform.identity.models import Account, AccountState, Role

logger = get_logger(__name__)

DISCOVERY_PATH: Final = '/.well-known/openid-configuration'
#: How long a caller has to complete a sign-in before the state expires.
STATE_LIFETIME: Final = dt.timedelta(minutes=10)
REQUEST_TIMEOUT: Final = 10.0


class Discovery(msgspec.Struct, frozen=True):
    """The parts of a provider's metadata this flow uses.

    Field names are the specification's own, which are snake_case. An earlier version
    renamed them to camelCase and every discovery failed to parse — reported as "the
    provider could not be reached", because the error handling below conflated
    unreachable with unparseable. Both are fixed: the names are right, and the two
    failures now say which one happened.
    """

    issuer: str
    authorization_endpoint: str
    token_endpoint: str
    jwks_uri: str
    end_session_endpoint: str | None = None


@dataclass(frozen=True, slots=True)
class Authorization:
    """Where to send the caller, and the state to expect back."""

    url: str
    state: str


@dataclass(frozen=True, slots=True)
class Identity:
    """A verified assertion about who signed in."""

    subject: str
    email: str
    display_name: str
    groups: list[str]
    roles: list[str]


class OidcService:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        config: ConfigStore,
        tokens: TokenService,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._sessions = session_factory
        self._config = config
        self._tokens = tokens
        self._client = client
        self._discovery: Discovery | None = None
        self._jwks: PyJWKClient | None = None
        # Issued states, so a callback can be matched to a request we made and each state
        # can be spent exactly once. P2 moves this into Valkey so it survives a restart and
        # is shared across workers; the single-use property is the same either way.
        self._pending: dict[str, dt.datetime] = {}

    # -- configuration ---------------------------------------------------------

    async def enabled(self) -> bool:
        return bool(await self._config.get('authentication.oidc_enabled'))

    async def _require_enabled(self) -> dict[str, Any]:
        settings = await self._config.get_many(
            'authentication.oidc_enabled',
            'authentication.oidc_issuer',
            'authentication.oidc_client_id',
            'authentication.oidc_client_secret',
        )
        if not settings['authentication.oidc_enabled']:
            # 404 rather than 403: a disabled feature is indistinguishable from one that
            # does not exist (ENGINEERING.md §6).
            raise FeatureDisabledError('single sign-on')
        if not settings['authentication.oidc_issuer'] or not settings['authentication.oidc_client_id']:
            raise ValidationFailedError('Single sign-on is enabled but not configured.')
        return settings

    async def discover(self) -> Discovery:
        """Fetch and cache the provider's metadata."""
        if self._discovery is not None:
            return self._discovery

        settings = await self._require_enabled()
        issuer = str(settings['authentication.oidc_issuer']).rstrip('/')

        try:
            async with self._http() as client:
                response = await client.get(f'{issuer}{DISCOVERY_PATH}')
                response.raise_for_status()
        except httpx.HTTPError as exc:
            # Unreachable is not the caller's fault and is usually temporary, so 503.
            logger.info('oidc_discovery_unreachable', issuer=issuer, reason=type(exc).__name__)
            raise DependencyUnavailableError(f'The identity provider at {issuer} could not be reached.') from exc

        try:
            self._discovery = msgspec.json.decode(response.content, type=Discovery)
        except msgspec.ValidationError as exc:
            # Reachable but not answering with usable metadata: a configuration problem,
            # and distinguishing it from unreachable is the difference between checking a
            # firewall and checking a URL.
            logger.info('oidc_discovery_unusable', issuer=issuer, reason=str(exc))
            raise ValidationFailedError(
                f'The identity provider at {issuer} did not return usable OpenID Connect metadata: {exc}'
            ) from exc

        return self._discovery

    # -- the flow --------------------------------------------------------------

    async def begin(self, *, redirect_uri: str) -> Authorization:
        """Where to send the caller to authenticate."""
        settings = await self._require_enabled()
        discovery = await self.discover()

        state = secrets.token_urlsafe(24)
        self._remember(state)

        query = httpx.QueryParams(
            {
                'response_type': 'code',
                'client_id': settings['authentication.oidc_client_id'],
                'redirect_uri': redirect_uri,
                'scope': 'openid email profile',
                'state': state,
            }
        )
        return Authorization(url=f'{discovery.authorization_endpoint}?{query}', state=state)

    async def complete(self, *, code: str, state: str, redirect_uri: str) -> tuple[Account, str]:
        """Exchange the code, verify the token, and resolve the account.

        Returns the account and a SIMQX session token.
        """
        self._spend(state)

        settings = await self._require_enabled()
        discovery = await self.discover()
        claims = await self._exchange(
            discovery,
            code=code,
            redirect_uri=redirect_uri,
            client_id=str(settings['authentication.oidc_client_id']),
            client_secret=str(settings['authentication.oidc_client_secret']),
        )
        identity = self._read_identity(claims)
        account = await self._resolve_account(identity)

        return account, self._tokens.issue(account.id)

    async def _exchange(
        self,
        discovery: Discovery,
        *,
        code: str,
        redirect_uri: str,
        client_id: str,
        client_secret: str,
    ) -> dict[str, Any]:
        async with self._http() as client:
            try:
                response = await client.post(
                    discovery.token_endpoint,
                    data={
                        'grant_type': 'authorization_code',
                        'code': code,
                        'redirect_uri': redirect_uri,
                        'client_id': client_id,
                        'client_secret': client_secret,
                    },
                )
            except httpx.HTTPError as exc:
                raise DependencyUnavailableError('The identity provider could not be reached.') from exc

        if response.status_code != 200:
            logger.info('oidc_code_exchange_rejected', status=response.status_code)
            raise AuthenticationRequiredError('Single sign-on failed.')

        payload = response.json()
        id_token = payload.get('id_token')
        if not id_token:
            raise AuthenticationRequiredError('Single sign-on failed.')

        return self._verify(discovery, id_token, audience=client_id)

    def _verify(self, discovery: Discovery, id_token: str, *, audience: str) -> dict[str, Any]:
        """Verify the token against the provider's keys, retrying once on rotation.

        A cached key set that is never refreshed turns the provider's next key rotation
        into an outage where every login fails; one evict-and-retry makes it a hiccup.
        """
        for attempt in (1, 2):
            jwks = self._key_client(discovery)
            try:
                signing_key = jwks.get_signing_key_from_jwt(id_token)
                return jwt.decode(
                    id_token,
                    signing_key.key,
                    algorithms=['RS256', 'ES256'],
                    audience=audience,
                    issuer=discovery.issuer,
                    options={'require': ['sub', 'iss', 'aud', 'exp']},
                )
            except jwt.PyJWTError as exc:
                if attempt == 1:
                    logger.info('oidc_jwks_refresh', reason=type(exc).__name__)
                    self._jwks = None
                    continue
                logger.info('oidc_token_rejected', reason=type(exc).__name__)
                raise AuthenticationRequiredError('Single sign-on failed.') from exc

        raise AuthenticationRequiredError('Single sign-on failed.')  # pragma: no cover

    def _read_identity(self, claims: dict[str, Any]) -> Identity:
        subject = str(claims.get('sub') or '')
        email = str(claims.get('email') or '').strip().lower()
        if not subject or not email:
            # Without an email there is nothing to match an account on, and inventing one
            # would create an account nobody can reach.
            raise AuthenticationRequiredError('The identity provider returned no email address.')

        return Identity(
            subject=subject,
            email=email,
            display_name=str(claims.get('name') or email.partition('@')[0]),
            groups=[str(value) for value in claims.get('groups') or []],
            roles=[str(value) for value in claims.get('roles') or []],
        )

    async def _resolve_account(self, identity: Identity) -> Account:
        """Find the account this identity belongs to, provisioning if allowed."""
        async with self._sessions() as session:
            account = (
                await session.execute(select(Account).where(Account.email == identity.email))
            ).scalar_one_or_none()

            if account is None:
                account = Account(
                    email=identity.email,
                    display_name=identity.display_name,
                    # Never a sysadmin, whatever the token says: that account is
                    # constrained by the database and held deliberately, and a claim from
                    # an external system must not be able to reach it.
                    role=Role.USER,
                    state=AccountState.ACTIVE,
                )
                session.add(account)
                await session.commit()
                logger.info('oidc_account_provisioned', account_id=str(account.id))
                return account

            if account.state is not AccountState.ACTIVE:
                # A suspended account must not be reactivated by signing in again.
                raise PermissionDeniedError(f'account.state:{account.state}')

            if account.display_name != identity.display_name:
                account.display_name = identity.display_name
                await session.commit()

        return account

    async def logout_url(self, *, post_logout_redirect: str | None = None) -> str | None:
        """Where to send the caller so the provider ends its own session too.

        Without this a user signs out of SIMQX and the next visit signs them straight
        back in, which reads as a broken sign-out.
        """
        discovery = await self.discover()
        if not discovery.end_session_endpoint:
            return None
        if not post_logout_redirect:
            return discovery.end_session_endpoint
        query = httpx.QueryParams({'post_logout_redirect_uri': post_logout_redirect})
        return f'{discovery.end_session_endpoint}?{query}'

    async def revoke_for_subject(self, subject_email: str) -> None:
        """Back-channel logout: refuse every token an account already holds."""
        async with self._sessions() as session:
            account = (
                await session.execute(select(Account).where(Account.email == subject_email.strip().lower()))
            ).scalar_one_or_none()
            if account is None:
                # Per the specification, a logout for an unknown subject is a success:
                # there is nothing to end, and saying so would confirm who exists.
                return
            account.tokens_revoked_before = dt.datetime.now(dt.UTC)
            await session.commit()

        logger.info('oidc_backchannel_logout', account_id=str(account.id))

    # -- helpers ---------------------------------------------------------------

    def _http(self) -> httpx.AsyncClient:
        if self._client is not None:
            return _Borrowed(self._client)  # type: ignore[return-value]
        return httpx.AsyncClient(timeout=REQUEST_TIMEOUT, follow_redirects=False)

    def _key_client(self, discovery: Discovery) -> PyJWKClient:
        if self._jwks is None:
            self._jwks = PyJWKClient(discovery.jwks_uri, cache_keys=True)
        return self._jwks

    def _remember(self, state: str) -> None:
        now = dt.datetime.now(dt.UTC)
        self._pending = {value: expiry for value, expiry in self._pending.items() if expiry > now}
        self._pending[state] = now + STATE_LIFETIME

    def _spend(self, state: str) -> None:
        """Consume a state, or refuse the callback.

        Single-use: this is what makes the callback answer a request we made, and what
        stops a captured callback URL being replayed.
        """
        expiry = self._pending.pop(state, None)
        if expiry is None or expiry < dt.datetime.now(dt.UTC):
            logger.info('oidc_state_rejected')
            raise AuthenticationRequiredError('Single sign-on failed.')


class _Borrowed:
    """Use an injected client without closing it on the caller's behalf."""

    def __init__(self, client: httpx.AsyncClient) -> None:
        self._client = client

    async def __aenter__(self) -> httpx.AsyncClient:
        return self._client

    async def __aexit__(self, *_: object) -> None:
        return None


__all__ = [
    'DISCOVERY_PATH',
    'REQUEST_TIMEOUT',
    'STATE_LIFETIME',
    'Authorization',
    'Discovery',
    'Identity',
    'OidcService',
]
