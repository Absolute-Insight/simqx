"""Health endpoints, with three distinct meanings.

Liveness answers unconditionally: the process is running. It consults nothing,
because a liveness probe that fails when a dependency is down converts a degraded
deployment into a restart loop.

Readiness (P2) will additionally require startup to have completed and the
database and Valkey to answer. It must use its own connection rather than a
request-scoped session: a session opened on a probe path and never cleaned up
poisons every later probe, which is a real incident class rather than a
hypothetical one.
"""

from typing import Annotated, Literal

import msgspec
from litestar import Router, get


class Liveness(msgspec.Struct, frozen=True):
    status: Literal['live'] = 'live'


@get(
    '/live',
    summary='Liveness',
    description='Answers whenever the process is running. Consults no dependency.',
    exclude_from_auth=True,
    sync_to_thread=False,
)
def liveness() -> Annotated[Liveness, msgspec.Meta(description='Always live.')]:
    return Liveness()


health_router = Router(path='/health', route_handlers=[liveness], tags=['health'])

__all__ = ['Liveness', 'health_router', 'liveness']
