"""The SCIM endpoints, in the shapes RFC 7643 and 7644 specify.

Errors use the SCIM error schema everywhere, not sometimes. The inherited implementation
returned a SCIM error body from one list endpoint and a plain HTTP error from the
equivalent single-resource endpoint, so a provisioning system had to handle both shapes for
the same condition.

Paths are the specification's — `/scim/v2/Users`, `/scim/v2/Groups` — because a
provisioning system is a client that cannot be changed to suit us. That is the one place
SIMQX inherits path names from anything, and it inherits them from a standard.
"""

import uuid
from typing import Any, Final

from litestar import Request, Response, Router, delete, get, patch, post, put
from litestar.di import Provide
from litestar.exceptions import HTTPException
from litestar.params import FromPath

from simqx.api.deps import Services, provide_container
from simqx.core.errors import (
    AuthenticationRequiredError,
    ConflictError,
    FeatureDisabledError,
    NotFoundError,
    SimqxError,
)
from simqx.platform.identity.models import Account, AccountState, Group
from simqx.platform.identity.scim.filters import InvalidFilterError
from simqx.platform.identity.scim.service import Page

SCIM_MEDIA_TYPE: Final = 'application/scim+json'
USER_SCHEMA: Final = 'urn:ietf:params:scim:schemas:core:2.0:User'
GROUP_SCHEMA: Final = 'urn:ietf:params:scim:schemas:core:2.0:Group'
LIST_SCHEMA: Final = 'urn:ietf:params:scim:api:messages:2.0:ListResponse'
ERROR_SCHEMA: Final = 'urn:ietf:params:scim:api:messages:2.0:Error'

#: The `scimType` a provisioning system reads to decide whether to retry, per RFC 7644 §3.12.
SCIM_TYPES: Final = {
    400: 'invalidValue',
    404: 'notFound',
    409: 'uniqueness',
}


def _user(account: Account) -> dict[str, Any]:
    return {
        'schemas': [USER_SCHEMA],
        'id': str(account.id),
        'externalId': account.scim_external_id,
        'userName': account.email,
        'displayName': account.display_name,
        'active': account.state is AccountState.ACTIVE,
        'emails': [{'value': account.email, 'primary': True}],
        'meta': {
            'resourceType': 'User',
            'created': account.created_at.isoformat() if account.created_at else None,
            'lastModified': account.updated_at.isoformat() if account.updated_at else None,
        },
    }


def _group(group: Group) -> dict[str, Any]:
    return {
        'schemas': [GROUP_SCHEMA],
        'id': str(group.id),
        'displayName': group.name,
        'meta': {'resourceType': 'Group'},
    }


def _list(page: Page, render: Any) -> dict[str, Any]:
    return {
        'schemas': [LIST_SCHEMA],
        'totalResults': page.total,
        'startIndex': page.start_index,
        'itemsPerPage': page.items_per_page,
        'Resources': [render(resource) for resource in page.resources],
    }


def _error(status: int, detail: str, scim_type: str | None = None) -> Response:
    body: dict[str, Any] = {'schemas': [ERROR_SCHEMA], 'status': str(status), 'detail': detail}
    resolved = scim_type or SCIM_TYPES.get(status)
    if resolved:
        body['scimType'] = resolved
    return Response(body, status_code=status, media_type=SCIM_MEDIA_TYPE)


def scim_exception_handler(_: Request, exc: Exception) -> Response:
    """Every SCIM failure, in the SCIM error shape.

    One shape for one condition, whichever endpoint produced it — the inherited
    implementation mixed SCIM bodies and plain HTTP errors for the same case, so a client
    had to handle both.
    """
    match exc:
        case InvalidFilterError():
            return _error(400, exc.detail, scim_type='invalidFilter')
        case FeatureDisabledError():
            return _error(404, 'Provisioning is not available on this deployment.')
        case AuthenticationRequiredError():
            return _error(401, 'Authentication is required.')
        case NotFoundError():
            return _error(404, exc.detail)
        case ConflictError():
            return _error(409, exc.detail)
        case SimqxError():
            return _error(exc.status, exc.detail)
        case HTTPException():
            return _error(exc.status_code, exc.detail or 'Request failed.')
    return _error(500, 'An unexpected error occurred.')


async def _authenticate(request: Request, services: Services) -> None:
    header = request.headers.get('authorization', '')
    presented = header.removeprefix('Bearer ').strip() if header.startswith('Bearer ') else None
    await services.scim.authenticate(presented)


@get('/Users', summary='List users', exclude_from_auth=True)
async def list_users(request: Request, services: Services) -> Response:
    await _authenticate(request, services)
    params = request.query_params
    page = await services.scim.list_users(
        filter_expression=params.get('filter'),
        start_index=int(params.get('startIndex') or 1),
        count=int(params['count']) if params.get('count') else None,
    )
    return Response(_list(page, _user), media_type=SCIM_MEDIA_TYPE)


@get('/Users/{account_id:uuid}', summary='Read a user', exclude_from_auth=True)
async def read_user(request: Request, services: Services, account_id: FromPath[uuid.UUID]) -> Response:
    await _authenticate(request, services)
    return Response(_user(await services.scim.get_user(account_id)), media_type=SCIM_MEDIA_TYPE)


@post('/Users', summary='Create a user', exclude_from_auth=True, status_code=201)
async def create_user(request: Request, services: Services, data: dict[str, Any]) -> Response:
    await _authenticate(request, services)
    account = await services.scim.create_user(
        user_name=str(data.get('userName') or ''),
        display_name=data.get('displayName'),
        external_id=data.get('externalId'),
        active=bool(data.get('active', True)),
    )
    return Response(_user(account), status_code=201, media_type=SCIM_MEDIA_TYPE)


@put('/Users/{account_id:uuid}', summary='Replace a user', exclude_from_auth=True)
async def replace_user(
    request: Request, services: Services, account_id: FromPath[uuid.UUID], data: dict[str, Any]
) -> Response:
    await _authenticate(request, services)
    account = await services.scim.replace_user(
        account_id,
        user_name=data.get('userName'),
        display_name=data.get('displayName'),
        external_id=data.get('externalId'),
        active=data.get('active'),
    )
    return Response(_user(account), media_type=SCIM_MEDIA_TYPE)


@patch('/Users/{account_id:uuid}', summary='Patch a user', exclude_from_auth=True)
async def patch_user(
    request: Request, services: Services, account_id: FromPath[uuid.UUID], data: dict[str, Any]
) -> Response:
    await _authenticate(request, services)
    account = await services.scim.patch_user(account_id, data.get('Operations') or data.get('operations') or [])
    return Response(_user(account), media_type=SCIM_MEDIA_TYPE)


@delete('/Users/{account_id:uuid}', summary='Deprovision a user', exclude_from_auth=True, status_code=204)
async def delete_user(request: Request, services: Services, account_id: FromPath[uuid.UUID]) -> None:
    await _authenticate(request, services)
    await services.scim.delete_user(account_id)


@get('/Groups', summary='List groups', exclude_from_auth=True)
async def list_groups(request: Request, services: Services) -> Response:
    await _authenticate(request, services)
    page = await services.scim.list_groups(filter_expression=request.query_params.get('filter'))
    return Response(_list(page, _group), media_type=SCIM_MEDIA_TYPE)


@post('/Groups', summary='Create a group', exclude_from_auth=True, status_code=201)
async def create_group(request: Request, services: Services, data: dict[str, Any]) -> Response:
    await _authenticate(request, services)
    members = [uuid.UUID(str(member['value'])) for member in data.get('members') or [] if member.get('value')]
    group = await services.scim.create_group(display_name=str(data.get('displayName') or ''), member_ids=members)
    return Response(_group(group), status_code=201, media_type=SCIM_MEDIA_TYPE)


@delete('/Groups/{group_id:uuid}', summary='Delete a group', exclude_from_auth=True, status_code=204)
async def delete_group(request: Request, services: Services, group_id: FromPath[uuid.UUID]) -> None:
    await _authenticate(request, services)
    await services.scim.delete_group(group_id)


@get('/ServiceProviderConfig', summary='What this implementation supports', exclude_from_auth=True)
async def service_provider_config(request: Request, services: Services) -> Response:
    """What a provisioning system should and should not attempt.

    Honest about the subset: patch and filter are supported, bulk and sort are not, and
    saying so up front stops a provider discovering it one failed request at a time.
    """
    await _authenticate(request, services)
    return Response(
        {
            'schemas': ['urn:ietf:params:scim:schemas:core:2.0:ServiceProviderConfig'],
            'patch': {'supported': True},
            'bulk': {'supported': False, 'maxOperations': 0, 'maxPayloadSize': 0},
            'filter': {'supported': True, 'maxResults': 100},
            'changePassword': {'supported': False},
            'sort': {'supported': False},
            'etag': {'supported': False},
            'authenticationSchemes': [
                {
                    'type': 'oauthbearertoken',
                    'name': 'OAuth Bearer Token',
                    'description': 'A static bearer token, compared in constant time.',
                }
            ],
        },
        media_type=SCIM_MEDIA_TYPE,
    )


scim_router = Router(
    path='/scim/v2',
    route_handlers=[
        list_users,
        read_user,
        create_user,
        replace_user,
        patch_user,
        delete_user,
        list_groups,
        create_group,
        delete_group,
        service_provider_config,
    ],
    dependencies={'services': Provide(provide_container)},
    # Registered per type rather than only as a catch-all. Litestar resolves an
    # exception to the most specific handler it can find, so the application's
    # `SimqxError` handler would otherwise outrank a router-level `Exception` one and
    # answer provisioning failures in the wrong shape.
    exception_handlers={
        SimqxError: scim_exception_handler,
        InvalidFilterError: scim_exception_handler,
        HTTPException: scim_exception_handler,
        Exception: scim_exception_handler,
    },
    tags=['provisioning'],
)

__all__ = [
    'ERROR_SCHEMA',
    'GROUP_SCHEMA',
    'LIST_SCHEMA',
    'SCIM_MEDIA_TYPE',
    'SCIM_TYPES',
    'USER_SCHEMA',
    'scim_exception_handler',
    'scim_router',
]
