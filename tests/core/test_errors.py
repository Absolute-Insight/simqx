"""The error taxonomy and its RFC 9457 problem-details representation.

Status codes are a contract, not a detail: the inherited codebase returned 400
for missing resources and 401 where 403 was correct, and clients grew to depend
on the wrong shapes. These tests pin the mapping.
"""

import pytest
from litestar import get
from litestar.testing import create_test_client

from simqx.core.errors import (
    AuthenticationRequiredError,
    ConflictError,
    FeatureDisabledError,
    NotFoundError,
    PermissionDeniedError,
    SimqxError,
    ValidationFailedError,
    exception_handlers,
)


@pytest.mark.parametrize(
    ('error', 'expected_status', 'expected_type'),
    [
        (NotFoundError('account', 'abc'), 404, 'not-found'),
        (PermissionDeniedError('workspace.models'), 403, 'permission-denied'),
        (AuthenticationRequiredError(), 401, 'authentication-required'),
        (ConflictError('sysadmin already exists'), 409, 'conflict'),
        (ValidationFailedError('token lifetime is malformed'), 422, 'validation-failed'),
        (FeatureDisabledError('channels'), 404, 'not-found'),
    ],
)
def test_error_maps_to_problem_details(error: SimqxError, expected_status: int, expected_type: str) -> None:
    # `raises` is typed for HTTPException; these are documented for the schema, and the
    # handlers under test are exactly what turn them into responses.
    @get('/boom', raises=[SimqxError])  # type: ignore[list-item]
    async def boom() -> None:
        raise error

    with create_test_client([boom], exception_handlers=exception_handlers()) as client:
        response = client.get('/boom')

    assert response.status_code == expected_status
    assert response.headers['content-type'].startswith('application/problem+json')
    body = response.json()
    assert body['type'] == f'https://simqx.invalid/problems/{expected_type}'
    assert body['status'] == expected_status
    assert body['title']
    assert body['detail']


def test_disabled_feature_is_indistinguishable_from_absent() -> None:
    """A disabled feature must 404 before any permission check reveals it exists.

    ENGINEERING.md §6: do not leak the existence of features a caller cannot
    reach. The two bodies must be byte-identical apart from the resource name.
    """
    disabled = FeatureDisabledError('channels').as_problem()
    absent = NotFoundError('feature', 'channels').as_problem()

    assert disabled['status'] == absent['status'] == 404
    assert disabled['type'] == absent['type']
    assert disabled['title'] == absent['title']


def test_permission_denied_does_not_echo_the_permission_to_the_client() -> None:
    """The named permission is for the audit trail, never for the response body.

    Enumerating permission names tells an attacker the shape of the authorisation
    model; the operator still needs it, so it lives on the exception.
    """
    error = PermissionDeniedError('admin.privacy')

    assert error.permission == 'admin.privacy'
    assert 'admin.privacy' not in str(error.as_problem())


def test_unexpected_exception_becomes_an_opaque_500() -> None:
    @get('/kaboom')
    async def kaboom() -> None:
        raise RuntimeError('connection string postgres://user:hunter2@db/simqx')

    with create_test_client([kaboom], exception_handlers=exception_handlers(), debug=False) as client:
        response = client.get('/kaboom')

    assert response.status_code == 500
    body = response.json()
    assert 'hunter2' not in response.text
    assert body['type'] == 'https://simqx.invalid/problems/internal-error'
