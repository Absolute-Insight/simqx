"""The application factory.

This is the single wiring point, and it is meant to stay short. The inherited
codebase concentrated 62 mount, middleware and router registrations in one
3,085-line module, which is how a wiring point becomes a place where behaviour
hides. Routers are assembled in ``simqx.api``; this module composes them with the
app-wide concerns (errors, logging, schema) and nothing else.
"""

from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from typing import Any

from litestar import Litestar
from litestar.datastructures import State
from litestar.openapi import OpenAPIConfig
from litestar.openapi.plugins import ScalarRenderPlugin

from simqx.api import API_PREFIX, ROUTERS
from simqx.core.container import Container, build_container
from simqx.core.env import Env, load_env
from simqx.core.errors import exception_handlers
from simqx.core.logging import configure_logging
from simqx.platform.audit.middleware import create_audit_middleware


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
    container: Container | None = None,
    extra_route_handlers: Sequence[Any] = (),
) -> Litestar:
    """Build the ASGI application.

    ``env`` is injected in tests; in production it is read from the process environment
    exactly once. ``container`` lets a test supply services built against its own
    database. ``extra_route_handlers`` mounts a probe endpoint under the real
    configuration for tests — it is not a production extension point.

    A container is only built when settings exist. Import must not require a configured
    environment: CI generates the OpenAPI schema and runs the free-threading probe with
    no database, and making import a deployment step would break both.
    """
    resolved_env = env if env is not None else _load_env_or_none()
    debug = bool(resolved_env and resolved_env.debug)
    configure_logging(debug=debug)

    resolved_container = container
    if resolved_container is None and resolved_env is not None:
        resolved_container = build_container(resolved_env)

    @asynccontextmanager
    async def lifespan(app: Litestar) -> AsyncIterator[None]:
        held = app.state.get('container')
        if held is not None:
            await held.start()
        try:
            yield
        finally:
            if held is not None:
                await held.stop()

    return Litestar(
        route_handlers=[*ROUTERS, *extra_route_handlers],
        openapi_config=_openapi_config(),
        exception_handlers=exception_handlers(),
        debug=debug,
        # Outermost, so it sees the status of every response including the ones an
        # exception handler produced.
        middleware=[create_audit_middleware],
        lifespan=[lifespan],
        state=State({'env': resolved_env, 'container': resolved_container}),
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
