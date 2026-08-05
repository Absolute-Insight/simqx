"""The webhook administration surface, and the order its refusals come in.

§6 fixes that order: a disabled feature answers **404 before** a permission check answers
403. The reason is that 403 is an admission — it tells an unauthorised caller the surface
exists and that they are simply not allowed near it. A deployment with webhooks switched off
should look like a deployment that never had them.

Which means the disabled check has to run before authorisation, and that is only observable
from a request made *without* the right to be there. Both of those cases are here.

Managing endpoints is sysadmin-only: an endpoint is an outbound path for events about
everybody, so it is not a thing a section-scoped administrator configures.
"""

from collections.abc import AsyncIterator

import pytest
from litestar import status_codes
from litestar.testing import AsyncTestClient
from sqlalchemy.ext.asyncio import AsyncEngine

from simqx.core.app import create_app
from simqx.core.container import Container
from simqx.core.env import load_env

pytestmark = pytest.mark.postgres

PASSWORD = 'a properly long password'
SECRET = 'w' * 40


@pytest.fixture
async def container(engine: AsyncEngine, postgres_url: str) -> Container:
    env = load_env({'SIMQX_DATABASE_URL': postgres_url, 'SIMQX_SECRET_KEY': SECRET, 'SIMQX_DEBUG': 'true'})
    built = Container(env=env, engine=engine)
    await built.start()
    return built


@pytest.fixture
async def client(container: Container) -> AsyncIterator[AsyncTestClient]:
    app = create_app(env=container.env, container=container)
    async with AsyncTestClient(app=app) as started:
        yield started


@pytest.fixture
async def owner(container: Container):
    """The deployment's owner, holding every surface there is."""
    return await container.bootstrap.create_sysadmin(email='owner@example.com', password=PASSWORD)


@pytest.fixture
async def sysadmin_token(container: Container, owner) -> str:
    return container.tokens.issue(owner.id)


@pytest.fixture
async def user_token(container: Container, owner) -> str:
    """An ordinary account: authenticated, and entitled to none of this."""
    account = await container.accounts.create(
        owner,
        email='someone@example.com',
        display_name='Someone',
        password=PASSWORD,
    )
    return container.tokens.issue(account.id)


@pytest.fixture
async def enable_webhooks(container: Container) -> None:
    """Turn the feature on, the way an administrator would."""
    await container.config.set('integration.webhooks_enabled', True)


async def test_a_disabled_feature_answers_404(client: AsyncTestClient, sysadmin_token: str) -> None:
    """Off by default, so this is the state a fresh deployment is in."""
    response = await client.get('/api/v1/webhooks', headers={'authorization': f'Bearer {sysadmin_token}'})

    assert response.status_code == status_codes.HTTP_404_NOT_FOUND


async def test_the_404_comes_before_the_403(client: AsyncTestClient, user_token: str) -> None:
    """The ordering §6 asks for, observed the only way it can be.

    An ordinary user asking about a disabled feature must get 404 — the same answer the
    sysadmin gets — rather than 403. A 403 here would confirm the surface exists to someone
    who has no business knowing.
    """
    response = await client.get('/api/v1/webhooks', headers={'authorization': f'Bearer {user_token}'})

    assert response.status_code == status_codes.HTTP_404_NOT_FOUND


async def test_an_enabled_feature_still_refuses_a_non_sysadmin(
    client: AsyncTestClient,
    user_token: str,
    enable_webhooks: None,
) -> None:
    """With the feature on, the permission check is what answers — and it says no."""
    response = await client.get('/api/v1/webhooks', headers={'authorization': f'Bearer {user_token}'})

    assert response.status_code == status_codes.HTTP_403_FORBIDDEN


async def test_an_unauthenticated_request_is_refused(client: AsyncTestClient, enable_webhooks: None) -> None:
    response = await client.get('/api/v1/webhooks')

    assert response.status_code == status_codes.HTTP_401_UNAUTHORIZED


async def test_a_sysadmin_lists_creates_and_deletes(
    client: AsyncTestClient,
    sysadmin_token: str,
    enable_webhooks: None,
) -> None:
    headers = {'authorization': f'Bearer {sysadmin_token}'}

    empty = await client.get('/api/v1/webhooks', headers=headers)
    assert empty.status_code == status_codes.HTTP_200_OK
    assert empty.json() == []

    created = await client.post(
        '/api/v1/webhooks',
        headers=headers,
        json={'label': 'ops', 'url': 'https://hooks.internal/events', 'patterns': ['account.*', 'auth.signed_in']},
    )
    assert created.status_code == status_codes.HTTP_201_CREATED
    assert sorted(created.json()['patterns']) == ['account.*', 'auth.signed_in']

    listed = await client.get('/api/v1/webhooks', headers=headers)
    assert [entry['label'] for entry in listed.json()] == ['ops']

    webhook_id = created.json()['id']
    disabled = await client.patch(f'/api/v1/webhooks/{webhook_id}', headers=headers, json={'enabled': False})
    assert disabled.json()['enabled'] is False

    removed = await client.delete(f'/api/v1/webhooks/{webhook_id}', headers=headers)
    assert removed.status_code == status_codes.HTTP_204_NO_CONTENT

    assert await (await client.get('/api/v1/webhooks', headers=headers)).aread() == b'[]'


async def test_a_filter_naming_no_declared_event_is_refused_at_save(
    client: AsyncTestClient,
    sysadmin_token: str,
    enable_webhooks: None,
) -> None:
    """The typo case. Stored, it would be an endpoint that silently never fires."""
    response = await client.post(
        '/api/v1/webhooks',
        headers={'authorization': f'Bearer {sysadmin_token}'},
        json={'label': 'typo', 'url': 'https://hooks.internal/x', 'patterns': ['account.crated']},
    )

    assert response.status_code == status_codes.HTTP_422_UNPROCESSABLE_ENTITY
    assert 'account.crated' in response.text


async def test_deleting_something_that_is_not_there_is_a_404(
    client: AsyncTestClient,
    sysadmin_token: str,
    enable_webhooks: None,
) -> None:
    response = await client.delete(
        '/api/v1/webhooks/00000000-0000-0000-0000-000000000000',
        headers={'authorization': f'Bearer {sysadmin_token}'},
    )

    assert response.status_code == status_codes.HTTP_404_NOT_FOUND
