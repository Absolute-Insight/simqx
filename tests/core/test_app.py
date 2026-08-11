"""The application factory and its health surface."""

from litestar import get
from litestar.testing import TestClient

from simqx.core.app import create_app
from simqx.core.errors import NotFoundError


def test_liveness_answers_without_touching_any_dependency() -> None:
    """Liveness must never consult the database or Valkey.

    A liveness probe that fails when a dependency is down turns a degraded
    deployment into a restart loop.
    """
    with TestClient(app=create_app()) as client:
        response = client.get('/api/v1/health/live')

    assert response.status_code == 200
    assert response.json() == {'status': 'live'}


def test_app_exposes_an_openapi_schema() -> None:
    """P6 generates its typed client from this schema, so it is a contract."""
    with TestClient(app=create_app()) as client:
        response = client.get('/api/v1/schema/openapi.json')

    assert response.status_code == 200
    schema = response.json()
    assert schema['info']['title'] == 'SIMQX'
    assert '/api/v1/health/live' in schema['paths']


def test_unknown_route_returns_problem_details() -> None:
    with TestClient(app=create_app()) as client:
        response = client.get('/api/v1/nope')

    assert response.status_code == 404
    assert response.headers['content-type'].startswith('application/problem+json')
    assert response.json()['type'] == 'https://simqx.invalid/problems/not-found'


def test_domain_errors_are_handled_app_wide() -> None:
    """The factory installs the handlers; controllers never repeat them."""

    # `raises` is typed for HTTPException; the factory's handlers are what map this one.
    @get('/api/v1/probe/missing', raises=[NotFoundError])  # type: ignore[list-item]
    async def missing() -> None:
        raise NotFoundError('account', 'nobody')

    with TestClient(app=create_app(extra_route_handlers=[missing])) as client:
        response = client.get('/api/v1/probe/missing')

    assert response.status_code == 404
