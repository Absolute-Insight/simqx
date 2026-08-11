"""Single sign-on, against a real identity provider.

These tests run a dex container and drive a genuine authorization-code flow: dex issues a
real code, our code exchanges it over the network, and the ID token is verified against
dex's published key set. A mocked provider would prove that our mock matches our
expectations, which is not the thing worth knowing.

Dex's mock connector is used so no login form has to be automated. Everything on our side
of the exchange — discovery, the code exchange, signature verification, claim reading,
provisioning, state handling — is the production path.
"""

import socket
import textwrap
import time
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from simqx.core.config.keys import build_registry
from simqx.core.config.store import ConfigStore
from simqx.core.errors import (
    AuthenticationRequiredError,
    FeatureDisabledError,
    PermissionDeniedError,
)
from simqx.core.security.tokens import TokenService
from simqx.platform.identity.models import Account, AccountState, Role
from simqx.platform.identity.services.oidc import OidcService

pytestmark = pytest.mark.postgres

SECRET = 'd' * 40
CLIENT_ID = 'simqx-test'
CLIENT_SECRET = 'simqx-test-secret'
REDIRECT_URI = 'http://localhost:9999/api/v1/auth/oidc/callback'
DEX_IMAGE = 'ghcr.io/dexidp/dex:v2.44.0'


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        return int(probe.getsockname()[1])


@pytest.fixture(scope='session')
def dex(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    """A dex instance reachable on the host, with a mock connector.

    The issuer must be the exact address our code will dial, because the token's issuer
    claim is checked against it — a mismatch there is the most common way this integration
    fails, so the test reproduces the real arrangement rather than papering over it.

    That requirement forces a chicken-and-egg: the issuer contains the port, and the port
    goes into the configuration file before the container starts. Finding a free port by
    binding and releasing one leaves a window where something else can take it, which is a
    race this suite lost once. So each attempt gets a fresh port and the whole setup is
    retried, rather than pretending the window is not there.
    """
    docker = pytest.importorskip('docker', reason='docker SDK is required for the identity provider')
    try:
        client = docker.from_env()
        client.ping()
    except Exception as exc:
        pytest.skip(f'Docker is unavailable: {exc}')

    failures: list[str] = []
    for attempt in range(3):
        port = _free_port()
        issuer = f'http://127.0.0.1:{port}/dex'
        config: Path = tmp_path_factory.mktemp(f'dex{attempt}') / 'config.yaml'
        config.write_text(_dex_config(issuer))
        config.chmod(0o644)

        container = client.containers.run(
            DEX_IMAGE,
            command=['dex', 'serve', '/etc/dex/config.yaml'],
            volumes={str(config): {'bind': '/etc/dex/config.yaml', 'mode': 'ro'}},
            ports={'5556/tcp': port},
            detach=True,
            remove=True,
        )
        if _wait_for_discovery(issuer):
            try:
                yield issuer
            finally:
                container.stop(timeout=5)
            return

        failures.append(container.logs().decode(errors='replace')[-800:])
        container.stop(timeout=5)

    pytest.fail('dex never became ready:\n' + '\n---\n'.join(failures))


def _dex_config(issuer: str) -> str:
    return textwrap.dedent(f"""
        issuer: {issuer}
        storage:
          type: memory
        web:
          http: 0.0.0.0:5556
        oauth2:
          skipApprovalScreen: true
        staticClients:
          - id: {CLIENT_ID}
            secret: {CLIENT_SECRET}
            name: SIMQX test
            redirectURIs:
              - {REDIRECT_URI}
        connectors:
          - type: mockCallback
            id: mock
            name: Mock
    """).strip()


def _wait_for_discovery(issuer: str, *, timeout: float = 45.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if httpx.get(f'{issuer}/.well-known/openid-configuration', timeout=2).status_code == 200:
                return True
        except httpx.HTTPError:
            pass
        time.sleep(0.4)
    return False


@pytest.fixture
async def oidc(engine: AsyncEngine, migrated: str, dex: str) -> OidcService:
    from simqx.core.db import create_session_factory

    factory = create_session_factory(engine)
    config = ConfigStore(factory, build_registry(), secret_key=SECRET)
    await config.set('authentication.oidc_enabled', True)
    await config.set('authentication.oidc_issuer', dex)
    await config.set('authentication.oidc_client_id', CLIENT_ID)
    await config.set('authentication.oidc_client_secret', CLIENT_SECRET)

    return OidcService(factory, config=config, tokens=TokenService(secret_key=SECRET, lifetime='7d'))


async def _authorization_code(authorize_url: str) -> tuple[str, str]:
    """Walk dex's mock connector and return the code and state it hands back.

    Redirects are followed manually and stopped at the callback: the callback URL belongs
    to an application that is not listening in this test, so following it would only
    produce a connection error. The query string it carries is the thing under test.
    """
    async with httpx.AsyncClient(follow_redirects=False, timeout=10) as client:
        url = authorize_url
        for _ in range(10):
            response = await client.get(url)
            if response.status_code not in {301, 302, 303, 307, 308}:
                pytest.fail(f'expected a redirect from {url}, got {response.status_code}')

            location = str(httpx.URL(url).join(response.headers['location']))
            if location.startswith(REDIRECT_URI):
                params = httpx.URL(location).params
                assert 'code' in params, f'no code in {location}'
                return params['code'], params['state']
            url = location

    pytest.fail('the provider did not reach the callback within ten redirects')


# -- the flow -----------------------------------------------------------------


async def test_discovery_reads_the_provider_metadata(oidc: OidcService, dex: str) -> None:
    discovery = await oidc.discover()

    assert discovery.issuer == dex
    assert discovery.authorization_endpoint.startswith(dex)
    assert discovery.jwks_uri.startswith(dex)


async def test_a_full_sign_in_provisions_an_account(oidc: OidcService, session: AsyncSession) -> None:
    """The whole exchange: a real code, a real token, verified against real keys."""
    from sqlalchemy import select

    authorization = await oidc.begin(redirect_uri=REDIRECT_URI)
    code, state = await _authorization_code(authorization.url)

    account, token = await oidc.complete(code=code, state=state, redirect_uri=REDIRECT_URI)

    assert account.role is Role.USER
    assert account.state is AccountState.ACTIVE
    assert token
    stored = (await session.execute(select(Account))).scalars().all()
    assert len(stored) == 1


async def test_signing_in_twice_reuses_the_account(oidc: OidcService, session: AsyncSession) -> None:
    from sqlalchemy import func, select

    for _ in range(2):
        authorization = await oidc.begin(redirect_uri=REDIRECT_URI)
        code, state = await _authorization_code(authorization.url)
        await oidc.complete(code=code, state=state, redirect_uri=REDIRECT_URI)

    total = (await session.execute(select(func.count()).select_from(Account))).scalar_one()
    assert total == 1


async def test_provisioning_never_creates_a_sysadmin(oidc: OidcService) -> None:
    """A claim in a token from another system must not reach that account.

    The deployment has exactly one sysadmin, constrained by the database and held
    deliberately; single sign-on provisions ordinary users and nothing else.
    """
    authorization = await oidc.begin(redirect_uri=REDIRECT_URI)
    code, state = await _authorization_code(authorization.url)

    account, _ = await oidc.complete(code=code, state=state, redirect_uri=REDIRECT_URI)

    assert account.role is Role.USER


async def test_a_suspended_account_cannot_sign_back_in(oidc: OidcService, session: AsyncSession) -> None:
    """Otherwise suspension is undone by whoever suspended them telling them to log in."""
    authorization = await oidc.begin(redirect_uri=REDIRECT_URI)
    code, state = await _authorization_code(authorization.url)
    account, _ = await oidc.complete(code=code, state=state, redirect_uri=REDIRECT_URI)

    stored = await session.get(Account, account.id)
    assert stored is not None
    stored.state = AccountState.DISABLED
    await session.commit()

    authorization = await oidc.begin(redirect_uri=REDIRECT_URI)
    code, state = await _authorization_code(authorization.url)

    with pytest.raises(PermissionDeniedError):
        await oidc.complete(code=code, state=state, redirect_uri=REDIRECT_URI)


# -- what the flow refuses ----------------------------------------------------


async def test_an_unknown_state_is_refused(oidc: OidcService) -> None:
    """The state is what makes the callback answer a request we made."""
    authorization = await oidc.begin(redirect_uri=REDIRECT_URI)
    code, _ = await _authorization_code(authorization.url)

    with pytest.raises(AuthenticationRequiredError):
        await oidc.complete(code=code, state='not-a-state-we-issued', redirect_uri=REDIRECT_URI)


async def test_a_state_cannot_be_replayed(oidc: OidcService) -> None:
    """Single-use, so a captured callback URL is worth nothing twice."""
    authorization = await oidc.begin(redirect_uri=REDIRECT_URI)
    code, state = await _authorization_code(authorization.url)
    await oidc.complete(code=code, state=state, redirect_uri=REDIRECT_URI)

    with pytest.raises(AuthenticationRequiredError):
        await oidc.complete(code=code, state=state, redirect_uri=REDIRECT_URI)


async def test_a_forged_code_is_refused(oidc: OidcService) -> None:
    authorization = await oidc.begin(redirect_uri=REDIRECT_URI)

    with pytest.raises(AuthenticationRequiredError):
        await oidc.complete(code='not-a-real-code', state=authorization.state, redirect_uri=REDIRECT_URI)


async def test_a_code_cannot_be_spent_twice(oidc: OidcService) -> None:
    """The provider enforces this, and we must surface it as a failed sign-in."""
    first = await oidc.begin(redirect_uri=REDIRECT_URI)
    code, state = await _authorization_code(first.url)
    await oidc.complete(code=code, state=state, redirect_uri=REDIRECT_URI)

    second = await oidc.begin(redirect_uri=REDIRECT_URI)
    with pytest.raises(AuthenticationRequiredError):
        await oidc.complete(code=code, state=second.state, redirect_uri=REDIRECT_URI)


async def test_the_flow_is_unavailable_when_the_feature_is_off(engine: AsyncEngine, migrated: str, dex: str) -> None:
    """404, not 403: a disabled feature is indistinguishable from one that never existed."""
    from simqx.core.db import create_session_factory

    factory = create_session_factory(engine)
    service = OidcService(
        factory,
        config=ConfigStore(factory, build_registry(), secret_key=SECRET),
        tokens=TokenService(secret_key=SECRET, lifetime='7d'),
    )

    with pytest.raises(FeatureDisabledError):
        await service.begin(redirect_uri=REDIRECT_URI)


# -- logout -------------------------------------------------------------------


async def test_back_channel_logout_revokes_the_account_s_sessions(oidc: OidcService, session: AsyncSession) -> None:
    authorization = await oidc.begin(redirect_uri=REDIRECT_URI)
    code, state = await _authorization_code(authorization.url)
    account, _ = await oidc.complete(code=code, state=state, redirect_uri=REDIRECT_URI)

    await oidc.revoke_for_subject(account.email)

    stored = await session.get(Account, account.id)
    assert stored is not None
    await session.refresh(stored)
    assert stored.tokens_revoked_before is not None


async def test_back_channel_logout_for_an_unknown_subject_is_a_success(oidc: OidcService) -> None:
    """Per the specification: there is nothing to end, and refusing would confirm who exists."""
    await oidc.revoke_for_subject('nobody@example.com')


async def test_a_provider_without_rp_initiated_logout_reports_none(oidc: OidcService) -> None:
    """Not every provider offers one, and dex is a working example.

    This test began by asserting a URL existed, and dex's metadata says otherwise: it
    advertises no end-session endpoint. The code was right and the assumption was wrong,
    so the contract is written down instead — a caller must handle `None`, and a
    deployment behind such a provider cannot end the provider's own session. The
    consequence is worth knowing: signing out of SIMQX leaves the provider's session
    intact, so the next visit signs the user straight back in.
    """
    assert await oidc.logout_url(post_logout_redirect='http://localhost:9999/') is None


async def test_the_logout_url_is_built_from_the_advertised_endpoint(oidc: OidcService) -> None:
    """When a provider does advertise one, the redirect is carried through.

    The discovery document is substituted rather than the provider changed: what is under
    test is our URL construction, and no provider needs to be involved in checking it.
    """
    from simqx.platform.identity.services.oidc import Discovery

    discovered = await oidc.discover()
    oidc._discovery = Discovery(
        issuer=discovered.issuer,
        authorization_endpoint=discovered.authorization_endpoint,
        token_endpoint=discovered.token_endpoint,
        jwks_uri=discovered.jwks_uri,
        end_session_endpoint=f'{discovered.issuer}/logout',
    )

    url = await oidc.logout_url(post_logout_redirect='http://localhost:9999/')

    assert url is not None
    assert url.startswith(f'{discovered.issuer}/logout')
    assert 'post_logout_redirect_uri=http' in url
