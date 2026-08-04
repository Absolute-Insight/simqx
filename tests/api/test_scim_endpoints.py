"""The SCIM endpoints over HTTP.

What matters here is the wire contract a provisioning system depends on: the paths from the
specification, the SCIM error schema on *every* failure, and the status codes a provider
uses to decide whether to retry.
"""

import pytest
from litestar.testing import AsyncTestClient
from sqlalchemy.ext.asyncio import AsyncEngine

from simqx.api.scim import ERROR_SCHEMA, LIST_SCHEMA, SCIM_MEDIA_TYPE, USER_SCHEMA
from simqx.core.app import create_app
from simqx.core.container import Container
from simqx.core.env import load_env

pytestmark = pytest.mark.postgres

SECRET = 'f' * 40
TOKEN = 'a-provisioning-token'
AUTH = {'authorization': f'Bearer {TOKEN}'}


@pytest.fixture
async def client(engine: AsyncEngine, postgres_url: str):
    env = load_env({'SIMQX_DATABASE_URL': postgres_url, 'SIMQX_SECRET_KEY': SECRET, 'SIMQX_DEBUG': 'true'})
    container = Container(env=env, engine=engine)
    app = create_app(env=env, container=container)

    async with AsyncTestClient(app=app) as client:
        await container.config.set('identity.scim_enabled', True)
        await container.config.set('identity.scim_token', TOKEN)
        yield client


async def test_creating_and_reading_a_user(client) -> None:
    created = await client.post(
        '/scim/v2/Users',
        headers=AUTH,
        json={'schemas': [USER_SCHEMA], 'userName': 'someone@example.com', 'externalId': 'idp-1'},
    )

    assert created.status_code == 201
    assert created.headers['content-type'].startswith(SCIM_MEDIA_TYPE)
    body = created.json()
    assert body['userName'] == 'someone@example.com'
    assert body['externalId'] == 'idp-1'
    assert body['active'] is True
    assert body['meta']['resourceType'] == 'User'

    read = await client.get(f'/scim/v2/Users/{body["id"]}', headers=AUTH)
    assert read.status_code == 200
    assert read.json()['id'] == body['id']


async def test_listing_uses_the_list_response_schema(client) -> None:
    await client.post('/scim/v2/Users', headers=AUTH, json={'userName': 'a@example.com'})
    await client.post('/scim/v2/Users', headers=AUTH, json={'userName': 'b@example.com'})

    response = await client.get('/scim/v2/Users', headers=AUTH)

    body = response.json()
    assert body['schemas'] == [LIST_SCHEMA]
    assert body['totalResults'] == 2
    assert body['startIndex'] == 1
    assert len(body['Resources']) == 2


async def test_filtering_by_username(client) -> None:
    await client.post('/scim/v2/Users', headers=AUTH, json={'userName': 'a@example.com'})
    await client.post('/scim/v2/Users', headers=AUTH, json={'userName': 'b@example.com'})

    response = await client.get('/scim/v2/Users?filter=userName eq "b@example.com"', headers=AUTH)

    body = response.json()
    assert body['totalResults'] == 1
    assert body['Resources'][0]['userName'] == 'b@example.com'


async def test_an_unparseable_filter_is_an_error_not_an_unfiltered_list(client) -> None:
    """The failure this implementation exists to avoid.

    A provisioning system asking for one user must never receive the whole directory
    because its filter was not understood.
    """
    await client.post('/scim/v2/Users', headers=AUTH, json={'userName': 'a@example.com'})

    response = await client.get('/scim/v2/Users?filter=userName co "a"', headers=AUTH)

    assert response.status_code == 400
    body = response.json()
    assert body['schemas'] == [ERROR_SCHEMA]
    assert body['scimType'] == 'invalidFilter'
    assert 'Resources' not in body


async def test_deactivating_through_patch(client) -> None:
    created = (await client.post('/scim/v2/Users', headers=AUTH, json={'userName': 'someone@example.com'})).json()

    response = await client.patch(
        f'/scim/v2/Users/{created["id"]}',
        headers=AUTH,
        json={'Operations': [{'op': 'replace', 'path': 'active', 'value': False}]},
    )

    assert response.status_code == 200
    assert response.json()['active'] is False


async def test_deprovisioning_returns_no_content(client) -> None:
    created = (await client.post('/scim/v2/Users', headers=AUTH, json={'userName': 'someone@example.com'})).json()

    response = await client.delete(f'/scim/v2/Users/{created["id"]}', headers=AUTH)

    assert response.status_code == 204
    assert (await client.get(f'/scim/v2/Users/{created["id"]}', headers=AUTH)).status_code == 404


async def test_every_failure_uses_the_scim_error_schema(client) -> None:
    """One shape for one condition, whichever endpoint produced it.

    The inherited implementation answered a missing user with a SCIM error body from the
    list endpoint and a plain HTTP error from the single-resource endpoint, so a client had
    to handle both for the same case.
    """
    import uuid

    missing = await client.get(f'/scim/v2/Users/{uuid.uuid7()}', headers=AUTH)
    unauthorised = await client.get('/scim/v2/Users')
    await client.post('/scim/v2/Users', headers=AUTH, json={'userName': 'dup@example.com'})
    duplicate = await client.post('/scim/v2/Users', headers=AUTH, json={'userName': 'dup@example.com'})

    for response, status, scim_type in (
        (missing, 404, 'notFound'),
        (unauthorised, 401, None),
        (duplicate, 409, 'uniqueness'),
    ):
        assert response.status_code == status, response.text
        body = response.json()
        assert body['schemas'] == [ERROR_SCHEMA]
        assert body['status'] == str(status)
        if scim_type:
            assert body['scimType'] == scim_type


async def test_a_wrong_token_is_refused(client) -> None:
    response = await client.get('/scim/v2/Users', headers={'authorization': 'Bearer the-wrong-token'})

    assert response.status_code == 401
    assert response.json()['schemas'] == [ERROR_SCHEMA]


async def test_the_service_provider_config_is_honest_about_the_subset(client) -> None:
    """Saying what is unsupported up front beats a provider discovering it request by request."""
    body = (await client.get('/scim/v2/ServiceProviderConfig', headers=AUTH)).json()

    assert body['patch']['supported'] is True
    assert body['filter']['supported'] is True
    assert body['bulk']['supported'] is False
    assert body['sort']['supported'] is False


async def test_groups_can_be_created_and_deleted(client) -> None:
    member = (await client.post('/scim/v2/Users', headers=AUTH, json={'userName': 'member@example.com'})).json()

    created = await client.post(
        '/scim/v2/Groups',
        headers=AUTH,
        json={'displayName': 'Engineering', 'members': [{'value': member['id']}]},
    )
    assert created.status_code == 201
    assert created.json()['displayName'] == 'Engineering'

    deleted = await client.delete(f'/scim/v2/Groups/{created.json()["id"]}', headers=AUTH)
    assert deleted.status_code == 204
