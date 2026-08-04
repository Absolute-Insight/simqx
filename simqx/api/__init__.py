"""API router assembly. Keep this thin — wiring only, never logic.

Every controller lives with its domain; this module only decides what is mounted
and under which path. The version prefix is defined here, once, so no controller
and no other module has to repeat it.
"""

from litestar import Router

from simqx.api.auth import auth_router
from simqx.api.health import health_router

API_PREFIX = '/api/v1'

api_router = Router(path=API_PREFIX, route_handlers=[health_router, auth_router])

__all__ = ['API_PREFIX', 'api_router']
