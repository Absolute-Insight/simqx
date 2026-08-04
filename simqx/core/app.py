"""The application factory.

This is the single wiring point, and it is meant to stay short. The inherited
codebase concentrated 62 mount, middleware and router registrations in one
3,085-line module, which is how a wiring point becomes a place where behaviour
hides. Routers are assembled in ``simqx.api``; this module composes them with the
app-wide concerns (errors, logging, schema) and nothing else.
"""

from collections.abc import Sequence
from typing import Any

from litestar import Litestar
from litestar.datastructures import State
from litestar.openapi import OpenAPIConfig
from litestar.openapi.plugins import ScalarRenderPlugin

from simqx.api import API_PREFIX, api_router
from simqx.core.env import Env, load_env
from simqx.core.errors import exception_handlers
from simqx.core.logging import configure_logging


def _openapi_config() -> OpenAPIConfig:
    """The schema is a contract: the frontend's typed client is generated from it."""
    return OpenAPIConfig(
        title='SIMQX',
        version='1',
        description='SIMQX platform API.',
        path=f'{API_PREFIX}/schema',
        render_plugins=[ScalarRenderPlugin()],
        use_handler_docstrings=True,
    )


def create_app(
    *,
    env: Env | None = None,
    extra_route_handlers: Sequence[Any] = (),
) -> Litestar:
    """Build the ASGI application.

    ``env`` is injected in tests; in production it is read from the process
    environment exactly once. ``extra_route_handlers`` exists for tests that need
    a probe endpoint mounted under the real app configuration — it is not a
    production extension point.
    """
    resolved_env = env if env is not None else _load_env_or_none()
    debug = bool(resolved_env and resolved_env.debug)
    configure_logging(debug=debug)

    return Litestar(
        route_handlers=[api_router, *extra_route_handlers],
        openapi_config=_openapi_config(),
        exception_handlers=exception_handlers(),
        debug=debug,
        state=State({'env': resolved_env}),
    )


def _load_env_or_none() -> Env | None:
    """Load settings, tolerating their absence.

    The application cannot serve requests without settings, but it must still be
    importable without them — the OpenAPI schema is generated in CI, where no
    database exists. Components that need settings resolve them from state and
    fail there, loudly, rather than making import a deployment step.
    """
    from simqx.core.errors import ValidationFailedError

    try:
        return load_env()
    except ValidationFailedError:
        return None


app = create_app()

__all__ = ['app', 'create_app']
