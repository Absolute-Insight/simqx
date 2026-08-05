"""One delivery attempt, on an io-worker.

Small on purpose. The decisions about *who* an event goes to were made by the sink before
this was queued; what is left is a bounded POST and an honest answer about how it went.

**Failure must propagate.** The task raises, so the broker retries it under the policy the
task was declared with. Swallowing a 503 would turn a queue with retries into a queue that
drops, which is the same class of mistake as an audit write that fails silently.

**Except when it cannot help.** A 4xx means the endpoint will not accept this payload —
wrong path, revoked credential, handler deleted. Retrying that four times is four requests
that were never going to work, and it buries the signal an administrator needs. Those raise
a permanent failure the broker does not retry.

**The switch is read here, not at publish.** An administrator turning webhooks off expects
deliveries already queued to stop, not only future ones.
"""

import httpx
import msgspec

from simqx.core.logging import get_logger
from simqx.platform.events.webhooks import Delivery

logger = get_logger(__name__)


class PermanentDeliveryError(Exception):
    """The endpoint will not accept this, so there is nothing to retry.

    Deliberately not an `HTTPStatusError`: the broker's retry policy keys on the exception,
    and a permanent failure that looks like a transient one gets retried.
    """


async def deliver(payload: Delivery, *, client: httpx.AsyncClient, enabled: bool, timeout_seconds: int) -> None:
    """Post one event to one endpoint."""
    if not enabled:
        # Checked at delivery rather than at publish, so turning the feature off stops what
        # is already queued instead of leaving a backlog to drain into somebody's endpoint.
        logger.info('webhook_delivery_skipped', webhook=payload.label, reason='disabled')
        return

    try:
        response = await client.post(
            payload.url,
            content=msgspec.json.encode(payload.event),
            headers={'content-type': 'application/json'},
            timeout=timeout_seconds,
        )
    except httpx.HTTPError:
        # Transport failed: unreachable, TLS, timeout. Worth another attempt later.
        logger.warning('webhook_delivery_failed', webhook=payload.label, reason='transport')
        raise

    if response.is_redirect:
        # The shared client does not follow redirects, and a redirect here is how an approved
        # destination becomes one nobody approved. Permanent: the configuration is wrong.
        logger.error('webhook_delivery_refused', webhook=payload.label, reason='redirect')
        raise PermanentDeliveryError(f'{payload.label} answered with a redirect; point the endpoint at its final URL.')

    if 400 <= response.status_code < 500:
        logger.error('webhook_delivery_rejected', webhook=payload.label, status=response.status_code)
        raise PermanentDeliveryError(f'{payload.label} rejected the event with {response.status_code}.')

    response.raise_for_status()
    logger.info('webhook_delivered', webhook=payload.label, status=response.status_code)


__all__ = ['PermanentDeliveryError', 'deliver']
