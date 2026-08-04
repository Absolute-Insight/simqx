"""The application, over HTTP.

P0's first verification check asks that SIMQX serve authenticated requests. These tests
drive the real ASGI application against a real database — claiming the deployment, signing
in, reading a session, signing out — because a service that works in isolation and an
application that serves are different claims.
"""

import pytest
from litestar.testing import AsyncTestClient
from sqlalchemy.ext.asyncio import AsyncEngine

from simqx.core.app import create_app
from simqx.core.container import Container
from simqx.core.env import load_env
from simqx.platform.identity.services.auth import SESSION_COOKIE

pytestmark = pytest.mark.postgres

PASSWORD = 'a properly long password'
SECRET = 'c' * 40


@pytest.fixture
async def client(engine: AsyncEngine, postgres_url: str):
    env = load_env(
        {
            'SIMQX_DATABASE_URL': postgres_url,
            'SIMQX_SECRET_KEY': SECRET,
            # Debug only so the session cookie is not marked secure over the test
            # client's plain HTTP; every other behaviour is the production path.
            'SIMQX_DEBUG': 'true',
        }
    )
    container = Container(env=env, engine=engine)
    app = create_app(env=env, container=container)

    async with AsyncTestClient(app=app) as client:
        yield client


async def _claim(client) -> None:
    response = await client.post('/api/v1/auth/setup', json={'email': 'owner@example.com', 'password': PASSWORD})
    assert response.status_code == 201, response.text


async def test_a_fresh_deployment_reports_itself_unclaimed(client) -> None:
    response = await client.get('/api/v1/auth/setup')

    assert response.status_code == 200
    assert response.json() == {'claimed': False}


async def test_claiming_creates_the_sysadmin_and_closes_the_window(client) -> None:
    await _claim(client)

    assert (await client.get('/api/v1/auth/setup')).json() == {'claimed': True}

    again = await client.post('/api/v1/auth/setup', json={'email': 'someone@example.com', 'password': PASSWORD})
    assert again.status_code == 409


async def test_sign_in_sets_an_httponly_cookie(client) -> None:
    """The token must not be reachable from JavaScript on any path.

    The inherited system left the single-sign-on cookie readable so the frontend could
    collect the token after a redirect, which made any script injection a session theft.
    """
    await _claim(client)

    response = await client.post('/api/v1/auth/sign-in', json={'email': 'owner@example.com', 'password': PASSWORD})

    assert response.status_code == 200
    header = response.headers['set-cookie']
    assert SESSION_COOKIE in header
    assert 'httponly' in header.lower()
    assert 'samesite=lax' in header.lower()
    # The body carries identity and permissions, never the token itself.
    assert 'token' not in response.json()


async def test_the_session_endpoint_describes_the_caller(client) -> None:
    await _claim(client)
    await client.post('/api/v1/auth/sign-in', json={'email': 'owner@example.com', 'password': PASSWORD})

    response = await client.get('/api/v1/auth/session')

    assert response.status_code == 200
    body = response.json()
    assert body['email'] == 'owner@example.com'
    assert body['role'] == 'sysadmin'
    assert body['state'] == 'active'
    # The resolved document travels with the session so an interface can decide what to
    # offer without another round trip; the server still re-checks every decision.
    assert body['permissions']['features']['api_keys'] is False


async def test_an_unauthenticated_request_is_401_with_problem_details(client) -> None:
    response = await client.get('/api/v1/auth/session')

    assert response.status_code == 401
    assert response.headers['content-type'].startswith('application/problem+json')
    assert response.json()['type'].endswith('/authentication-required')


async def test_a_wrong_password_says_nothing_useful(client) -> None:
    await _claim(client)

    wrong = await client.post(
        '/api/v1/auth/sign-in', json={'email': 'owner@example.com', 'password': 'not the password'}
    )
    unknown = await client.post('/api/v1/auth/sign-in', json={'email': 'nobody@example.com', 'password': PASSWORD})

    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json()['detail'] == unknown.json()['detail']


async def test_signing_out_ends_the_session(client) -> None:
    await _claim(client)
    await client.post('/api/v1/auth/sign-in', json={'email': 'owner@example.com', 'password': PASSWORD})
    assert (await client.get('/api/v1/auth/session')).status_code == 200

    signed_out = await client.post('/api/v1/auth/sign-out')

    assert signed_out.status_code == 204
    # The cookie is cleared, and the token is refused even if a client kept a copy.
    assert (await client.get('/api/v1/auth/session')).status_code == 401


async def test_a_revoked_token_is_refused_even_when_presented_as_a_header(client) -> None:
    """Cookie and header are the same token verified the same way."""
    await _claim(client)
    await client.post('/api/v1/auth/sign-in', json={'email': 'owner@example.com', 'password': PASSWORD})
    token = client.cookies[SESSION_COOKIE]

    await client.post('/api/v1/auth/sign-out')
    client.cookies.clear()

    response = await client.get('/api/v1/auth/session', headers={'authorization': f'Bearer {token}'})

    assert response.status_code == 401


async def test_a_malformed_body_is_a_validation_error_not_a_crash(client) -> None:
    response = await client.post('/api/v1/auth/sign-in', json={'email': 'owner@example.com'})

    assert response.status_code in {400, 422}


async def test_the_schema_documents_the_authentication_surface(client) -> None:
    """P6 generates its typed client from this, so the surface is a contract."""
    schema = (await client.get('/api/v1/schema/openapi.json')).json()

    assert '/api/v1/auth/sign-in' in schema['paths']
    assert '/api/v1/auth/session' in schema['paths']
    assert '/api/v1/health/live' in schema['paths']


async def test_framework_errors_are_problem_details_not_500s(client) -> None:
    """Routing and validation failures must not be reported as our fault.

    This is a regression test. The catch-all exception handler originally claimed every
    framework exception too, since those are exceptions as well, so an incomplete request
    body came back as a 500 telling the caller nothing about what was wrong with it.
    """
    incomplete = await client.post('/api/v1/auth/sign-in', json={'email': 'owner@example.com'})
    wrong_method = await client.delete('/api/v1/auth/session')

    assert incomplete.status_code == 400
    assert incomplete.headers['content-type'].startswith('application/problem+json')
    assert incomplete.json()['type'].endswith('/validation-failed')

    assert wrong_method.status_code == 405
    assert wrong_method.json()['type'].endswith('/method-not-allowed')


async def test_single_sign_on_is_absent_until_configured(client) -> None:
    """404, because a disabled feature must be indistinguishable from one that never was.

    An interface asks whether single sign-on exists in order to decide whether to offer the
    button; a 403 would answer a different question, and would confirm the feature exists
    to anyone probing.
    """
    response = await client.get('/api/v1/auth/oidc/start', follow_redirects=False)

    assert response.status_code == 404
    assert response.json()['type'].endswith('/not-found')


async def test_the_callback_refuses_a_request_with_no_code(client) -> None:
    response = await client.get('/api/v1/auth/oidc/callback?state=whatever', follow_redirects=False)

    assert response.status_code == 401
