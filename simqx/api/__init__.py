"""API router assembly. Keep this thin — wiring only, never logic.

Every controller lives with its domain; this module only decides what is mounted
and under which path. The version prefix is defined here, once, so no controller
and no other module has to repeat it.
"""

from litestar import Router
from litestar.types import ControllerRouterHandler

from simqx.api.audit import audit_router
from simqx.api.auth import auth_router
from simqx.api.health import health_router
from simqx.api.scim import scim_router
from simqx.api.webhooks import webhooks_router

API_PREFIX = '/api/v1'

#: SCIM lives outside the versioned prefix: its paths come from RFC 7644, and a
#: provisioning system is a client that cannot be changed to suit our layout.
ROUTERS: tuple[ControllerRouterHandler, ...] = (
    Router(path=API_PREFIX, route_handlers=[health_router, auth_router, audit_router, webhooks_router]),
    scim_router,
)

api_router = ROUTERS[0]

__all__ = ['API_PREFIX', 'ROUTERS', 'api_router']
