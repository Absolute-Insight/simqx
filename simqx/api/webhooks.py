"""Managing event webhook endpoints.

Sysadmin-only. An endpoint is an outbound path for events about everybody in the
deployment, so it is not something a section-scoped administrator configures — the same
reasoning that keeps the extensibility surfaces off sections entirely (P0's governing rule).

**The disabled check runs before the permission check**, which is §6's ordering and is not
an accident of arrangement. A 403 is an admission: it tells a caller the surface exists and
that they are merely not allowed near it. A deployment with webhooks switched off should look
like one that never had them, to everybody — including someone with no business asking.

Both checks live in one guard, in that order, rather than in each handler. A guard runs before
the handler and before its dependencies, so an unauthorised request never reaches the code
that would have loaded endpoints for it; and one guard is one place to read the ordering,
which is the part worth being able to check at a glance.
"""

import uuid
from typing import Annotated, Any

import msgspec
from litestar import Router, delete, get, patch, post
from litestar.connection import ASGIConnection
from litestar.di import Provide
from litestar.handlers.base import BaseRouteHandler
from litestar.params import Parameter
from litestar.status_codes import HTTP_201_CREATED, HTTP_204_NO_CONTENT

from simqx.api.deps import Services, container_of, provide_container, resolve_account
from simqx.core.errors import FeatureDisabledError
from simqx.platform.events.repository import EndpointSnapshot
from simqx.platform.identity.services.auth import require_sysadmin

WEBHOOKS_ENABLED = 'integration.webhooks_enabled'

WebhookId = Annotated[uuid.UUID, Parameter(description='The endpoint to act on.')]


class WebhookView(msgspec.Struct, frozen=True):
    """One endpoint, as an administrator sees it."""

    id: uuid.UUID
    label: str
    url: str
    enabled: bool
    patterns: list[str]
    account_ids: list[uuid.UUID]
    group_ids: list[uuid.UUID]


class NewWebhook(msgspec.Struct, frozen=True):
    label: str
    url: str
    patterns: list[str]
    enabled: bool = True
    account_ids: list[uuid.UUID] = msgspec.field(default_factory=list)
    group_ids: list[uuid.UUID] = msgspec.field(default_factory=list)


class WebhookChange(msgspec.Struct, frozen=True):
    """What may be changed without recreating the endpoint."""

    enabled: bool


async def enabled_then_sysadmin(connection: ASGIConnection, _: BaseRouteHandler) -> None:
    """404 before 403 (§6), in that order and for that reason.

    The feature check is a database read, which is why this is a guard on the connection
    rather than something declarative: it needs the container, and it needs to happen before
    the account is resolved so an unauthorised caller learns nothing from the difference.
    """
    container = container_of(connection)
    if not await container.config.get(WEBHOOKS_ENABLED):
        raise FeatureDisabledError('event webhooks')

    require_sysadmin(await resolve_account(connection))


def _view(snapshot: EndpointSnapshot, *, enabled: bool) -> WebhookView:
    return WebhookView(
        id=snapshot.id,
        label=snapshot.label,
        url=snapshot.url,
        enabled=enabled,
        patterns=list(snapshot.patterns),
        account_ids=list(snapshot.account_ids),
        group_ids=list(snapshot.group_ids),
    )


@get('/', summary='List webhook endpoints')
async def list_webhooks(services: Services) -> list[WebhookView]:
    endpoints = await services.webhooks.all_endpoints()
    # The listing includes disabled endpoints — silencing one keeps its configuration — so
    # the flag is read back from the enabled set rather than inferred from the query.
    live = {snapshot.id for snapshot in await services.webhooks.enabled_endpoints()}
    return [_view(snapshot, enabled=snapshot.id in live) for snapshot in endpoints]


@post('/', summary='Add a webhook endpoint', status_code=HTTP_201_CREATED)
async def create_webhook(data: NewWebhook, services: Services) -> WebhookView:
    """Filters are validated against the catalog here, before anything is stored."""
    snapshot = await services.webhooks.create(
        label=data.label,
        url=data.url,
        patterns=data.patterns,
        enabled=data.enabled,
        account_ids=data.account_ids,
        group_ids=data.group_ids,
    )
    return _view(snapshot, enabled=data.enabled)


@patch('/{webhook_id:uuid}', summary='Enable or disable a webhook endpoint')
async def change_webhook(webhook_id: WebhookId, data: WebhookChange, services: Services) -> WebhookView:
    snapshot = await services.webhooks.set_enabled(webhook_id, enabled=data.enabled)
    return _view(snapshot, enabled=data.enabled)


@delete('/{webhook_id:uuid}', summary='Remove a webhook endpoint', status_code=HTTP_204_NO_CONTENT)
async def remove_webhook(webhook_id: WebhookId, services: Services) -> None:
    await services.webhooks.delete(webhook_id)


webhooks_router: Any = Router(
    path='/webhooks',
    route_handlers=[list_webhooks, create_webhook, change_webhook, remove_webhook],
    dependencies={'services': Provide(provide_container)},
    guards=[enabled_then_sysadmin],
    tags=['webhooks'],
)

__all__ = ['NewWebhook', 'WebhookChange', 'WebhookView', 'enabled_then_sysadmin', 'webhooks_router']
